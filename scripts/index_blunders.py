#!/usr/bin/env python3
"""Build the retrieval index: documents, FTS5 and embeddings.

    python3 scripts/index_blunders.py --rebuild
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from blunderchess.db import DEFAULT_DB, init_db  # noqa: E402
from blunderchess.search import index_documents  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--rebuild", action="store_true", help="drop and re-embed everything")
    args = parser.parse_args()

    conn = init_db(args.db)
    started = time.monotonic()
    stats = index_documents(conn, rebuild=args.rebuild)
    elapsed = time.monotonic() - started
    print(
        f"indexed {stats['documents']} documents, "
        f"embedded {stats['embedded']} new, {elapsed:.1f}s"
    )
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
