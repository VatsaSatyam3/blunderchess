#!/usr/bin/env python3
"""Batch-review recent games into the blunders table.

One Stockfish process serves the whole run. Spawning a process per position is
what made a single-game review take ~17s; reusing the handle is the difference
between minutes and hours.

    python3 scripts/batch_review.py --limit 50 --mine SpartanV333
"""

from __future__ import annotations

import argparse
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import chess.engine  # noqa: E402

from blunderchess.blunders import analyse_game, save  # noqa: E402
from blunderchess.db import DEFAULT_DB, init_db  # noqa: E402
from blunderchess.engine import find_engine  # noqa: E402


def _side_for(row, username: str) -> str | None:
    if (row["white"] or "").lower() == username.lower():
        return "w"
    if (row["black"] or "").lower() == username.lower():
        return "b"
    return None


def _reviewed(conn, game_id: str, depth: int, side: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM reviews WHERE game_id = ? AND depth = ? AND side = ?",
            (game_id, depth, side),
        ).fetchone()
        is not None
    )


def _fmt(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60}m{seconds % 60:02d}s"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--limit", type=int, default=50, help="most recent games to review")
    parser.add_argument("--depth", type=int, default=12)
    parser.add_argument("--mine", help="only count moves by this username")
    parser.add_argument("--redo", action="store_true", help="review games even if already done")
    parser.add_argument("--dry-run", action="store_true", help="analyse without writing")
    args = parser.parse_args()

    conn = init_db(args.db)
    path = find_engine()
    if path is None:
        print("stockfish is not on PATH")
        return 1

    games = conn.execute(
        "SELECT id, white, black, played_on FROM games ORDER BY played_on DESC LIMIT ?",
        (args.limit,),
    ).fetchall()
    if not games:
        print("no games in the store")
        return 1

    done = skipped = 0
    totals: Counter[str] = Counter()
    started = time.monotonic()

    with chess.engine.SimpleEngine.popen_uci(path) as handle:
        for index, game in enumerate(games, start=1):
            side = "both"
            if args.mine:
                resolved = _side_for(game, args.mine)
                if resolved is None:
                    skipped += 1
                    continue
                side = resolved

            if not args.redo and _reviewed(conn, game["id"], args.depth, side):
                skipped += 1
                continue

            t0 = time.monotonic()
            mistakes = analyse_game(conn, game["id"], depth=args.depth, handle=handle)
            if side != "both":
                mistakes = [m for m in mistakes if m.side == side]

            if not args.dry_run:
                save(conn, game["id"], mistakes)
                conn.execute(
                    """
                    INSERT OR REPLACE INTO reviews (game_id, depth, side, mistakes)
                    VALUES (?, ?, ?, ?)
                    """,
                    (game["id"], args.depth, side, len(mistakes)),
                )
                conn.commit()

            counts = Counter(m.kind for m in mistakes)
            totals.update(counts)
            done += 1

            elapsed = time.monotonic() - t0
            average = (time.monotonic() - started) / index
            eta = average * (len(games) - index)
            print(
                f"[{index}/{len(games)}] {game['id']}  "
                f"{counts['blunder']}B {counts['mistake']}M {counts['inaccuracy']}I  "
                f"{elapsed:4.1f}s  eta {_fmt(eta)}"
            )

    elapsed = time.monotonic() - started
    label = "analysed" if args.dry_run else "saved"
    print()
    print(
        f"{done} games reviewed, {skipped} skipped, "
        f"{len(games)} selected, {_fmt(elapsed)}"
    )
    print(
        f"{label}: {totals['blunder']} blunders, {totals['mistake']} mistakes, "
        f"{totals['inaccuracy']} inaccuracies"
    )
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
