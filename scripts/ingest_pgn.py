#!/usr/bin/env python3
"""Ingest one or more PGN files into the BlunderChess position store."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from blunderchess.db import DEFAULT_DB, init_db  # noqa: E402
from blunderchess.ingest import ingest_pgn  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path, help="PGN files to ingest")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="path to the sqlite file")
    args = parser.parse_args()

    conn = init_db(args.db)
    total = 0
    for path in args.paths:
        stats = ingest_pgn(path, conn)
        total += stats.games
        print(
            f"{path.name}: {stats.games} games, {stats.plies} plies, "
            f"{stats.positions} new positions, {stats.skipped} skipped"
        )

    print(f"\nStored {total} new games in {args.db}")
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
