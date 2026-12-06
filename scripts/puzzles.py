#!/usr/bin/env python3
"""List, show and solve puzzles built from your own blunders.

    python3 scripts/puzzles.py --list
    python3 scripts/puzzles.py --show               # a random puzzle
    python3 scripts/puzzles.py --show 8f2a          # id prefix
    python3 scripts/puzzles.py --solve 8f2a --move Nf5
    python3 scripts/puzzles.py --give-up 8f2a

Solving is checked in UCI/SAN against the stored Stockfish move. Nothing is
graded by a language model. The same functions back the MCP server, so the
terminal and an agent see identical answers.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from blunderchess import service  # noqa: E402
from blunderchess.chessview import board_text, side_to_move  # noqa: E402
from blunderchess.db import DEFAULT_DB, init_db  # noqa: E402


def _show(puzzle: dict) -> None:
    game = puzzle["game"]
    print(
        f"puzzle {puzzle['id'][:12]}   {game['white']} vs {game['black']}   "
        f"{game['played_on']}   {game['result']}"
    )
    print(
        f"{puzzle['phase']} · move {puzzle['ply']} · "
        f"{puzzle['motif'] or 'no motif'} · gap {puzzle['gap_cp']} cp"
    )
    print(f"{side_to_move(puzzle['fen']).title()} to move")
    print()
    print(board_text(puzzle["fen"]))
    print()
    print(puzzle["fen"])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--show", nargs="?", const="random", metavar="ID")
    parser.add_argument("--solve", metavar="ID")
    parser.add_argument("--give-up", metavar="ID")
    parser.add_argument("--move", help="your answer, SAN or UCI")
    parser.add_argument("--motif", help="filter by motif")
    parser.add_argument("--phase", help="filter by phase")
    parser.add_argument("--limit", type=int, default=25)
    args = parser.parse_args()

    conn = init_db(args.db)
    total = conn.execute("SELECT COUNT(*) FROM puzzles").fetchone()[0]

    try:
        if args.solve:
            if not args.move:
                print("--solve needs --move")
                return 2
            result = service.check_move(conn, args.solve, args.move)
            if result["correct"]:
                print(f"correct — {result['line_san']}")
                return 0
            print(result["message"])
            return 1

        if args.give_up:
            puzzle = service.get_puzzle(conn, args.give_up, reveal=True)
            _show(puzzle)
            print()
            print(f"solution: {puzzle['solution']}")
            print(f"line:     {puzzle['line_san']}")
            return 0

        if args.show:
            if args.show == "random":
                puzzle = service.next_puzzle(
                    conn, motif=args.motif, phase=args.phase
                )
            else:
                puzzle = service.get_puzzle(conn, args.show)
            _show(puzzle)
            return 0
    except LookupError as exc:
        print(str(exc) if total else "no puzzles yet — run scripts/build_puzzles.py")
        return 1
    except ValueError as exc:
        print(str(exc))
        return 1

    if total == 0:
        print("no puzzles yet — run scripts/build_puzzles.py")
        return 1

    try:
        puzzles = service.list_puzzles(
            conn, motif=args.motif, phase=args.phase, limit=args.limit
        )
    except ValueError as exc:
        print(str(exc))
        return 1

    print(f"{total} puzzles in store, showing {len(puzzles)}")
    print(f"{'id':<12} {'phase':<10} {'motif':<16} {'gap':>5}  game")
    for puzzle in puzzles:
        game = puzzle["game"]
        print(
            f"{puzzle['id'][:12]:<12} {(puzzle['phase'] or '-'):<10} "
            f"{(puzzle['motif'] or '-'):<16} {puzzle['gap_cp']:>5}  "
            f"{game['white']} vs {game['black']}"
        )
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
