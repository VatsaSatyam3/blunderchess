#!/usr/bin/env python3
"""Analyse a position with the engine service and print the top lines."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from blunderchess.db import DEFAULT_DB, init_db  # noqa: E402
from blunderchess.engine import analyse, format_score  # noqa: E402

START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fen", nargs="?", default=START, help="position to analyse")
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--depth", type=int, default=14)
    parser.add_argument("--multipv", type=int, default=5)
    args = parser.parse_args()

    conn = init_db(args.db)
    result = analyse(conn, args.fen, depth=args.depth, multipv=args.multipv)

    print(f"position  {result.key}")
    print(f"engine    {result.engine}  depth {result.depth}")
    print()
    for line in result.lines:
        print(f"  {line.rank}. {line.uci:<6} {format_score(line):>8}")
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
