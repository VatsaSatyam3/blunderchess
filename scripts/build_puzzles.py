#!/usr/bin/env python3
"""Build engine-verified puzzles from your flagged moves.

    python3 scripts/build_puzzles.py --limit 20          # taste the yield
    python3 scripts/build_puzzles.py --rebuild           # full run, resumable
    python3 scripts/build_puzzles.py --depth 18 --min-cost 150

Each candidate gets a depth-18 multipv=3 check for a unique best move, then a
multipv=2 check that the opponent's reply is forced. Rejections are recorded in
`puzzle_attempts`, so an interrupted run resumes where it stopped.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import chess.engine  # noqa: E402

from blunderchess.blunders import MISTAKE_COST  # noqa: E402
from blunderchess.db import DEFAULT_DB, init_db  # noqa: E402
from blunderchess.engine import find_engine  # noqa: E402
from blunderchess.puzzles import build  # noqa: E402


def _fmt(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60}m{seconds % 60:02d}s"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--depth", type=int, default=18)
    parser.add_argument("--min-cost", type=int, default=MISTAKE_COST)
    parser.add_argument("--limit", type=int, default=None, help="candidates this run")
    parser.add_argument("--rebuild", action="store_true", help="forget every puzzle and attempt")
    parser.add_argument("--quiet", action="store_true", help="only print kept puzzles")
    args = parser.parse_args()

    conn = init_db(args.db)
    if args.rebuild:
        conn.execute("DELETE FROM puzzles")
        conn.execute("DELETE FROM puzzle_attempts")
        conn.commit()

    path = find_engine()
    if path is None:
        print("stockfish is not on PATH; falling back to Lichess cloud eval")

    started = time.monotonic()

    def progress(index: int, total: int, candidate, verdict) -> None:
        if args.quiet and verdict.puzzle is None:
            return
        elapsed = time.monotonic() - started
        eta = elapsed / index * (total - index)
        detail = ""
        if verdict.puzzle is not None:
            detail = (
                f"gap {verdict.gap_cp:>4}  {verdict.puzzle.solution_san:<7} "
                f"{verdict.puzzle.motif or '-'}"
            )
        else:
            detail = verdict.reason
        print(
            f"[{index:>3}/{total}] {verdict.status:<16} {candidate.ref:<14} "
            f"{detail}  eta {_fmt(eta)}"
        )

    context = (
        chess.engine.SimpleEngine.popen_uci(path)
        if path is not None
        else _null_context()
    )
    with context as handle:
        stats = build(
            conn,
            depth=args.depth,
            min_cost=args.min_cost,
            limit=args.limit,
            handle=handle,
            on_candidate=progress,
        )

    elapsed = time.monotonic() - started
    total = conn.execute("SELECT COUNT(*) FROM puzzles").fetchone()[0]
    print()
    print(
        f"assessed {stats['candidates']} candidates in {_fmt(elapsed)}: "
        f"{stats['kept']} kept, {stats['saved']} new, "
        f"{stats['duplicates']} transpositions"
    )
    if stats["rejected"]:
        breakdown = ", ".join(
            f"{reason} {count}" for reason, count in sorted(stats["rejected"].items())
        )
        print(f"rejected: {breakdown}")
    print(f"puzzles in store: {total}")
    conn.close()
    return 0


class _null_context:
    def __enter__(self):
        return None

    def __exit__(self, *exc):
        return False


if __name__ == "__main__":
    raise SystemExit(main())
