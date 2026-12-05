#!/usr/bin/env python3
"""Name your recurring weaknesses.

    python3 scripts/weaknesses.py
    python3 scripts/weaknesses.py --user SpartanV333 --top 5
    python3 scripts/weaknesses.py --json

The output is deliberately blunt: cost-weighted, capped, and ranked. A single
mate swing should not define your profile, so each move contributes at most
10 pawns.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from blunderchess.db import DEFAULT_DB, init_db  # noqa: E402
from blunderchess.profile import Profile, build_profile  # noqa: E402


def _table(title: str, buckets, limit: int) -> None:
    if not buckets:
        print(f"\n{title}: nothing to report")
        return
    print(f"\n{title}")
    print(f"  {'':<24} {'moves':>6} {'cost':>8} {'avg':>8}")
    for bucket in buckets[:limit]:
        print(
            f"  {bucket.label:<24} {bucket.count:>6} {bucket.cost:>8} "
            f"{bucket.average:>8.1f}"
        )


def render(profile: Profile, top: int) -> None:
    print(f"{profile.total} flagged moves, {profile.capped_cost} centipawns (capped)")
    if profile.kinds:
        counts = ", ".join(
            f"{kind} {count}" for kind, count in sorted(profile.kinds.items())
        )
        print(f"classification: {counts}")

    _table("worst motifs", profile.by_motif, top)
    _table("worst phases", profile.by_phase, top)
    _table("worst openings", profile.by_opening, top)
    _table("by colour", profile.by_side, top)

    weaknesses = profile.weaknesses(top)
    print("\nheadline")
    if not weaknesses:
        print("  no motifs tagged — run scripts/tag_motifs.py")
    else:
        for index, bucket in enumerate(weaknesses, start=1):
            print(f"  {index}. {bucket.label} ({bucket.count} moves, cost {bucket.cost})")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--user", default=None, help="only this player's moves")
    parser.add_argument("--top", type=int, default=5)
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args()

    conn = init_db(args.db)
    profile = build_profile(conn, user=args.user)
    conn.close()

    if profile.total == 0:
        print("no blunders found — run scripts/batch_review.py first")
        return 1

    if args.json:
        print(
            json.dumps(
                {
                    "total": profile.total,
                    "kinds": profile.kinds,
                    "capped_cost": profile.capped_cost,
                    "motifs": [bucket.__dict__ for bucket in profile.by_motif],
                    "phases": [bucket.__dict__ for bucket in profile.by_phase],
                    "openings": [bucket.__dict__ for bucket in profile.by_opening],
                    "sides": [bucket.__dict__ for bucket in profile.by_side],
                },
                indent=2,
            )
        )
    else:
        render(profile, args.top)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
