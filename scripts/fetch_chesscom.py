#!/usr/bin/env python3
"""Download Chess.com games for a player and write them as one PGN file.

Chess.com's public API returns JSON, not PGN, and it rejects requests that do
not send a User-Agent. Each game object carries its own `pgn` string; this
script stitches those strings into a single file the ingester already reads.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

USER_AGENT = "blunderchess/0.1 (github.com/satyamvatsa)"
BASE = "https://api.chess.com/pub/player/{user}/games/{year}/{month:02d}"


def fetch_month(user: str, year: int, month: int) -> list[dict]:
    """Return the games for one month. A missing month is empty, not an error."""
    request = urllib.request.Request(
        BASE.format(user=user, year=year, month=month),
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response).get("games", [])
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return []
        raise


def games_to_pgn(games: list[dict]) -> str:
    """Concatenate the per-game PGN strings. Games without PGN are skipped."""
    blocks = [game["pgn"].strip() for game in games if game.get("pgn")]
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def month_range(months: int, end: date | None = None) -> list[tuple[int, int]]:
    """Most recent `months` months, oldest first."""
    cursor = end or date.today()
    year, month = cursor.year, cursor.month
    out: list[tuple[int, int]] = []
    for _ in range(months):
        out.append((year, month))
        month -= 1
        if month == 0:
            month = 12
            year -= 1
    return list(reversed(out))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("user", help="Chess.com username")
    parser.add_argument("--months", type=int, default=3, help="how many months back")
    parser.add_argument("--out", type=Path, default=Path("data/pgn/chesscom.pgn"))
    args = parser.parse_args()

    collected: list[dict] = []
    for year, month in month_range(args.months):
        games = fetch_month(args.user, year, month)
        collected.extend(games)
        print(f"{year}-{month:02d}: {len(games)} games")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(games_to_pgn(collected), encoding="utf-8")
    print(f"\n{len(collected)} games -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
