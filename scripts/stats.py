#!/usr/bin/env python3
"""Print a summary of the BlunderChess position store."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from blunderchess.db import DEFAULT_DB, connect  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--user", help="your username, to split results by colour")
    args = parser.parse_args()

    conn = connect(args.db)

    games = conn.execute("SELECT COUNT(*) FROM games").fetchone()[0]
    plies = conn.execute("SELECT COUNT(*) FROM plies").fetchone()[0]
    positions = conn.execute("SELECT COUNT(*) FROM positions").fetchone()[0]
    print(f"games      {games:>8,}")
    print(f"plies      {plies:>8,}")
    print(f"positions  {positions:>8,}")
    if games:
        print(f"avg plies  {plies / games:>8.1f}")

    print("\nphase")
    for row in conn.execute(
        "SELECT phase, COUNT(*) c FROM positions GROUP BY phase ORDER BY c DESC"
    ):
        print(f"  {row['phase']:<11} {row['c']:>8,}")

    print("\nmost repeated positions")
    for row in conn.execute(
        """
        SELECT p.phase, COUNT(DISTINCT pl.game_id) AS games, p.key
        FROM positions p
        JOIN plies pl ON pl.position_key = p.key
        GROUP BY p.key
        ORDER BY games DESC
        LIMIT 5
        """
    ):
        print(f"  {row['games']:>5} games  {row['phase']:<10} {row['key'][:44]}")

    if args.user:
        print(f"\nresults for {args.user}")
        for colour in ("white", "black"):
            rows = conn.execute(
                f"SELECT result, COUNT(*) c FROM games WHERE {colour} = ? GROUP BY result",
                (args.user,),
            ).fetchall()
            tally = {row["result"]: row["c"] for row in rows}
            win_code = "1-0" if colour == "white" else "0-1"
            loss_code = "0-1" if colour == "white" else "1-0"
            wins = tally.get(win_code, 0)
            losses = tally.get(loss_code, 0)
            draws = tally.get("1/2-1/2", 0)
            print(f"  as {colour:<5} {wins:>4}W {losses:>4}L {draws:>4}D")

    print("\ntop ECO codes")
    for row in conn.execute(
        """
        SELECT eco, COUNT(*) c FROM games
        WHERE eco IS NOT NULL AND eco != ''
        GROUP BY eco ORDER BY c DESC LIMIT 5
        """
    ):
        print(f"  {row['eco']:<6} {row['c']:>5} games")

    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
