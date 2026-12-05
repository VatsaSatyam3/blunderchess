#!/usr/bin/env python3
"""Hybrid search over your own blunders.

    python3 scripts/search.py "endgame blunders" --k 5
    python3 scripts/search.py "queen side attack" --vector-only
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from blunderchess.blunders import cost_label
from blunderchess.db import DEFAULT_DB, init_db  # noqa: E402
from blunderchess.search import search  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query")
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--k", type=int, default=10)
    parser.add_argument("--keyword-only", action="store_true")
    parser.add_argument("--vector-only", action="store_true")
    parser.add_argument("--rerank", action="store_true", help="rescore the shortlist with a cross-encoder")
    parser.add_argument("--fen", action="store_true", help="also print the position")
    args = parser.parse_args()

    if args.keyword_only and args.vector_only:
        print("pick at most one of --keyword-only / --vector-only")
        return 1

    conn = init_db(args.db)
    hits = search(
        conn,
        args.query,
        k=args.k,
        use_keyword=not args.vector_only,
        use_vector=not args.keyword_only,
        rerank=args.rerank,
    )
    if not hits:
        total = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        if total == 0:
            print("no documents indexed — run scripts/index_blunders.py")
        else:
            print("no matches")
        return 1

    for index, hit in enumerate(hits, start=1):
        score = hit.rerank_score if hit.rerank_score is not None else hit.score
        print(
            f"{index:2}. {score:+.4f}  {hit.played_on}  "
            f"{hit.white} vs {hit.black} {hit.result}"
        )
        print(f"    {hit.text}")
        if args.fen:
            print(f"    {hit.fen}")
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
