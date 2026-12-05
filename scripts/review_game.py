#!/usr/bin/env python3
"""Review one stored game and rank its mistakes."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from blunderchess.blunders import analyse_game, cost_label, save  # noqa: E402
from blunderchess.db import DEFAULT_DB, init_db  # noqa: E402
from blunderchess.ingest import ingest_pgn  # noqa: E402


def _move_label(move_no: int, side: str) -> str:
    return f"{move_no}. " if side == "w" else f"{move_no}..."


def _ingest_file(conn, path: Path, number: int) -> str | None:
    """Put a PGN file in the store and return the id of the game to review."""
    if not path.exists():
        print(f"no such file: {path}")
        return None
    try:
        stats = ingest_pgn(path, conn)
    except Exception as exc:  # malformed input must not leave half a game behind
        conn.rollback()
        print(f"could not read {path}: {exc}")
        return None

    if stats.skipped:
        print(f"{path.name}: skipped {stats.skipped} invalid game(s)")
    if not stats.ids:
        print(f"no valid games in {path}")
        return None
    if not 1 <= number <= len(stats.ids):
        print(f"{path.name} has {len(stats.ids)} game(s); --game must be 1..{len(stats.ids)}")
        return None
    if len(stats.ids) > 1:
        print(f"{path.name}: {len(stats.ids)} games, reviewing game {number}")
    return stats.ids[number - 1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(DEFAULT_DB))
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--game-id", help="game already in the store")
    source.add_argument("--pgn", type=Path, help="PGN file to ingest and review")
    parser.add_argument("--game", type=int, default=1, help="which game in --pgn (1-based)")
    parser.add_argument("--list", action="store_true", help="list games and exit")
    parser.add_argument("--depth", type=int, default=12)
    parser.add_argument("--top", type=int, default=8)
    parser.add_argument("--mine", help="only report moves by this username")
    parser.add_argument("--save", action="store_true", help="write rows to the blunders table")
    args = parser.parse_args()

    conn = init_db(args.db)

    if args.list:
        rows = conn.execute(
            "SELECT id, white, black, result, played_on FROM games ORDER BY played_on DESC LIMIT 20"
        ).fetchall()
        for row in rows:
            print(f"{row['id']}  {row['white']} vs {row['black']}  {row['result']}  {row['played_on']}")
        conn.close()
        return 0

    if args.pgn:
        game_id = _ingest_file(conn, args.pgn, args.game)
        if game_id is None:
            conn.close()
            return 1
    elif args.game_id:
        game_id = args.game_id
    else:
        row = conn.execute("SELECT id FROM games ORDER BY played_on DESC LIMIT 1").fetchone()
        if row is None:
            print("no games in the store")
            return 1
        game_id = row["id"]

    info = conn.execute(
        "SELECT white, black, result, played_on, pgn FROM games WHERE id = ?", (game_id,)
    ).fetchone()
    if info is None:
        print(f"no game with id {game_id}")
        return 1

    print(f"Game   {info['white']} vs {info['black']}  {info['result']}  {info['played_on']}")
    print(f"Depth  {args.depth}")

    mistakes = analyse_game(conn, game_id, depth=args.depth)
    if args.mine:
        mine_side = None
        if info["white"].lower() == args.mine.lower():
            mine_side = "w"
        elif info["black"].lower() == args.mine.lower():
            mine_side = "b"
        if mine_side is None:
            print(f"{args.mine} did not play this game")
            return 1
        mistakes = [m for m in mistakes if m.side == mine_side]

    if args.save:
        save(conn, game_id, mistakes)

    counts = {"blunder": 0, "mistake": 0, "inaccuracy": 0}
    for mistake in mistakes:
        counts[mistake.kind] += 1

    print(f"Found  {counts['blunder']} blunders, {counts['mistake']} mistakes, "
          f"{counts['inaccuracy']} inaccuracies")
    print()

    worst = sorted(mistakes, key=lambda m: m.cost, reverse=True)[: args.top]
    if not worst:
        print("  nothing above the inaccuracy threshold")
    for mistake in worst:
        label = _move_label(mistake.move_no, mistake.side)
        best = mistake.best_uci or "?"
        print(
            f"  {label:<7} {mistake.san:<8} {mistake.kind:<11} "
            f"cost {cost_label(mistake.cost):>14}  best {best}"
        )

    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
