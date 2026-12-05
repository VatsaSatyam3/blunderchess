#!/usr/bin/env python3
"""Attach motifs to stored blunders. No engine required.

    python3 scripts/tag_motifs.py
    python3 scripts/tag_motifs.py --rebuild
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import chess  # noqa: E402

from blunderchess.db import DEFAULT_DB, init_db  # noqa: E402
from blunderchess.motifs import detect_motifs, replay  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--rebuild", action="store_true", help="drop every motif first")
    args = parser.parse_args()

    conn = init_db(args.db)
    if args.rebuild:
        conn.execute("DELETE FROM blunder_motifs")
        conn.commit()

    rows = conn.execute(
        "SELECT game_id, ply, uci, best_uci, cost FROM blunders ORDER BY game_id, ply"
    ).fetchall()
    if not rows:
        print("no blunders to tag — run scripts/batch_review.py first")
        return 1

    by_game: dict[str, list] = defaultdict(list)
    for row in rows:
        by_game[row["game_id"]].append(row)

    counts: Counter[str] = Counter()
    skipped = 0
    for game_id, items in by_game.items():
        pgn = conn.execute(
            "SELECT pgn FROM games WHERE id = ?", (game_id,)
        ).fetchone()["pgn"]
        boards = replay(pgn)
        conn.execute("DELETE FROM blunder_motifs WHERE game_id = ?", (game_id,))

        for row in items:
            ply = row["ply"]
            if not 1 <= ply < len(boards):
                skipped += 1
                continue
            move = chess.Move.from_uci(row["uci"])
            before = boards[ply - 1]
            if move not in before.legal_moves:
                skipped += 1
                continue
            motifs = detect_motifs(before, move, row["cost"], row["best_uci"])
            for motif in motifs:
                conn.execute(
                    "INSERT OR IGNORE INTO blunder_motifs (game_id, ply, motif) "
                    "VALUES (?, ?, ?)",
                    (game_id, ply, motif),
                )
                counts[motif] += 1

    conn.commit()
    print(f"tagged {len(rows)} blunders across {len(by_game)} games, {skipped} skipped")
    if counts:
        width = max(len(motif) for motif in counts)
        for motif, count in counts.most_common():
            print(f"  {motif:<{width}} {count:>5}")
    else:
        print("  no motifs detected")
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
