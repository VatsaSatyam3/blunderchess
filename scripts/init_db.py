#!/usr/bin/env python3
"""Create or verify the BlunderChess position store."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from blunderchess.db import DEFAULT_DB, init_db  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(DEFAULT_DB), help="path to the sqlite file")
    args = parser.parse_args()

    conn = init_db(args.db)
    tables = [
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
        )
    ]
    print(f"Initialised {args.db}")
    print("Tables:", ", ".join(tables))
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
