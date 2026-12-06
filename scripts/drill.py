#!/usr/bin/env python3
"""Interactive drill loop: solve your own blunders until you ask to stop.

    python3 scripts/drill.py
    python3 scripts/drill.py --phase middlegame --count 10
    python3 scripts/drill.py --motif "allowed mate" --hint

One attempt per puzzle. An illegal or unreadable move is re-prompted (typos
should not cost you); a legal but wrong move is recorded and the solution is
shown. `hint`, `skip`, `quit` are typed at the move prompt.

Everything is verified by the stored Stockfish solution. The loop is also what
the MCP tools expose, so a terminal session and an agent session share state.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from blunderchess import service  # noqa: E402
from blunderchess.chessview import board_text, side_to_move  # noqa: E402
from blunderchess.db import DEFAULT_DB, init_db  # noqa: E402

HELP = """\
  <move>    SAN (Nf3) or UCI (g1f3)
  hint      show the motif and phase, not the move
  skip      give up on this puzzle and see the line
  quit      end the session
"""


def _show(puzzle: dict) -> None:
    game = puzzle["game"]
    print()
    print(
        f"[{puzzle['id'][:10]}] {game['white']} vs {game['black']} "
        f"({game['played_on']})"
    )
    print(
        f"{puzzle['phase']} · move {puzzle['ply']} · "
        f"{puzzle['motif'] or 'no motif'}"
    )
    print(f"{side_to_move(puzzle['fen']).title()} to move")
    print()
    print(board_text(puzzle["fen"]))
    if puzzle.get("hint"):
        print(f"\nhint: {puzzle['hint']}")


def _prompt() -> str:
    try:
        return input("\nyour move> ").strip()
    except EOFError:
        return "quit"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--motif", help="only this motif")
    parser.add_argument("--phase", help="opening, middlegame or endgame")
    parser.add_argument("--count", type=int, default=10, help="0 = until quit")
    parser.add_argument("--hint", action="store_true", help="show motif up front")
    args = parser.parse_args()

    conn = init_db(args.db)
    if conn.execute("SELECT COUNT(*) FROM puzzles").fetchone()[0] == 0:
        print("no puzzles yet — run scripts/build_puzzles.py")
        return 1

    tried: list[str] = []
    solved = 0
    streak = 0
    best_streak = 0
    limit = args.count or None

    try:
        while limit is None or len(tried) < limit:
            try:
                puzzle = service.next_puzzle(
                    conn,
                    motif=args.motif,
                    phase=args.phase,
                    hint=args.hint,
                    exclude=tried,
                )
            except LookupError as exc:
                print(str(exc))
                break

            _show(puzzle)
            tried.append(puzzle["id"])

            while True:
                answer = _prompt()
                if answer in {"quit", "exit", "q"}:
                    raise KeyboardInterrupt
                if answer in {"help", "?"}:
                    print(HELP)
                    continue
                if answer == "hint":
                    print(f"hint: {puzzle['motif'] or 'no motif'} · {puzzle['phase']}")
                    continue
                if answer in {"skip", "giveup", "give-up"}:
                    revealed = service.give_up(conn, puzzle["id"])
                    print(f"\nsolution: {revealed['solution']}  ({revealed['line_san']})")
                    streak = 0
                    break
                if not answer:
                    continue

                try:
                    result = service.check_move(conn, puzzle["id"], answer)
                except ValueError as exc:
                    print(f"{exc} — try again")
                    continue

                if result["correct"]:
                    solved += 1
                    streak += 1
                    best_streak = max(best_streak, streak)
                    print(f"\ncorrect — {result['line_san']}")
                    print(f"solved {solved} · streak {streak}")
                else:
                    revealed = service.get_puzzle(
                        conn, puzzle["id"], reveal=True
                    )
                    print(f"\nnot the engine's move. solution: {revealed['solution']}")
                    print(f"line: {revealed['line_san']}")
                    streak = 0
                break

    except KeyboardInterrupt:
        print("\nstopped.")

    stats = service.get_progress(conn)
    print()
    print(
        f"session: {len(tried)} shown, {solved} solved, best streak {best_streak}"
    )
    print(
        f"store:   {stats['solved']}/{stats['puzzles']} solved, "
        f"{stats['accuracy']:.0%} accuracy over {stats['attempts']} attempts"
    )
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
