#!/usr/bin/env python3
"""Evaluate retrieval modes against SQL-labelled queries.

    python3 scripts/eval_search.py
    python3 scripts/eval_search.py --verbose

`recall@10` is capped by relevant-set size; `hit@10` is the fair headline.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from blunderchess.db import DEFAULT_DB, init_db  # noqa: E402
from blunderchess.evaluation import CASES, evaluate, summarise  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--k", type=int, default=10)
    parser.add_argument("--verbose", action="store_true", help="per-query breakdown")
    args = parser.parse_args()

    conn = init_db(args.db)
    total = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    if total == 0:
        print("no documents indexed — run scripts/index_blunders.py")
        return 1

    def report(case, results):
        cells = "  ".join(
            f"{name}:{results[name][-1]['recall']:.2f}" for name in results
        )
        print(f"  {case.query:<32} {cells}")

    started = time.monotonic()
    used, results = evaluate(
        conn, k=args.k, on_case=report if args.verbose else None
    )
    elapsed = time.monotonic() - started

    if not used:
        print("no labelled queries matched the corpus")
        return 1

    print()
    print(f"{'mode':<14} {'recall@' + str(args.k):>10} {'precision@' + str(args.k):>13} "
          f"{'mrr@' + str(args.k):>8} {'hit@' + str(args.k):>7}")
    print("-" * 56)
    for name, rows in results.items():
        summary = summarise(rows)
        print(
            f"{name:<14} {summary['recall']:>10.3f} {summary['precision']:>13.3f} "
            f"{summary['mrr']:>8.3f} {summary['hit']:>7.3f}"
        )

    print()
    small = {
        name: [row for row in rows if row["relevant"] <= args.k]
        for name, rows in results.items()
    }
    if any(small.values()):
        print(f"small-set recall (relevant <= {args.k}):")
        for name, rows in small.items():
            if rows:
                mean = sum(row["recall"] for row in rows) / len(rows)
                print(f"  {name:<14} {mean:.3f}  ({len(rows)} cases)")

    print()
    print(
        f"{len(used)}/{len(CASES)} cases had relevant documents, {elapsed:.1f}s"
    )
    print("recall@k is capped by relevant-set size; hit@k is the fair success metric.")
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
