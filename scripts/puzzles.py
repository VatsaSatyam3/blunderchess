#!/usr/bin/env python3
"""List, show and solve puzzles built from your own blunders.

    python3 scripts/puzzles.py --list
    python3 scripts/puzzles.py --show               # a random puzzle
    python3 scripts/puzzles.py --show 8f2a          # id prefix
    python3 scripts/puzzles.py --solve 8f2a --move Nf5
    python3 scripts/puzzles.py --give-up 8f2a

Solving is checked in UCI/SAN against the stored Stockfish move. Nothing is
graded by a language model.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import chess  # noqa: E402

from blunderchess.db import DEFAULT_DB, init_db  # noqa: E402

COLUMNS = (
    "p.id, p.game_id, p.ply, p.fen, p.solution_uci, p.solution_san, "
    "p.line_uci, p.gap_cp, p.mate_in, p.motif, p.phase, "
    "g.white, g.black, g.played_on, g.result"
)


def _row(conn, puzzle_id: str):
    """Resolve an id prefix. Returns (row, error_message)."""
    puzzle_id = puzzle_id.strip()
    if not puzzle_id:
        return None, "no puzzle id given"
    rows = conn.execute(
        f"SELECT {COLUMNS} FROM puzzles p JOIN games g ON g.id = p.game_id "
        "WHERE p.id LIKE ? ORDER BY p.gap_cp DESC",
        (puzzle_id + "%",),
    ).fetchall()
    if not rows:
        return None, f"no puzzle starts with {puzzle_id!r}"
    if len(rows) > 1:
        choices = ", ".join(row["id"][:12] for row in rows[:6])
        return None, f"{len(rows)} puzzles match; use more characters: {choices}"
    return rows[0], None


def _random(conn, motif: str | None, phase: str | None):
    clauses, params = [], []
    if motif:
        clauses.append("p.motif = ?")
        params.append(motif)
    if phase:
        clauses.append("p.phase = ?")
        params.append(phase)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return conn.execute(
        f"SELECT {COLUMNS} FROM puzzles p JOIN games g ON g.id = p.game_id "
        f"{where} ORDER BY RANDOM() LIMIT 1",
        params,
    ).fetchone()


def _side_to_move(row) -> str:
    return "White" if chess.Board(row["fen"]).turn else "Black"


def _san_line(fen: str, line_uci: str) -> str:
    board = chess.Board(fen)
    parts: list[str] = []
    for uci in line_uci.split():
        try:
            move = chess.Move.from_uci(uci)
        except ValueError:
            break
        if move not in board.legal_moves:
            break
        if board.turn:
            parts.append(f"{board.fullmove_number}.")
        parts.append(board.san(move))
        board.push(move)
    return " ".join(parts)


def _show(row) -> None:
    board = chess.Board(row["fen"])
    print(f"puzzle {row['id'][:12]}   {row['white']} vs {row['black']}   "
          f"{row['played_on']}   {row['result']}")
    print(
        f"{row['phase']} · move {row['ply']} · {row['motif'] or 'no motif'} · "
        f"gap {row['gap_cp']} cp"
    )
    print(f"{_side_to_move(row)} to move")
    print()
    print(
        board.unicode(
            invert_color=not board.turn, borders=True, empty_square="."
        )
    )
    print()
    print(row["fen"])


def _solved(row, move_text: str) -> tuple[bool, str]:
    board = chess.Board(row["fen"])
    try:
        move = board.parse_san(move_text)
    except ValueError:
        try:
            move = chess.Move.from_uci(move_text)
        except ValueError:
            return False, f"{move_text!r} is not a move"
    if move not in board.legal_moves:
        return False, f"{move_text!r} is not legal here"
    if move.uci() != row["solution_uci"]:
        return False, "that is not the engine's move"
    return True, _san_line(row["fen"], row["line_uci"])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--show", nargs="?", const="random", metavar="ID")
    parser.add_argument("--solve", metavar="ID")
    parser.add_argument("--give-up", metavar="ID")
    parser.add_argument("--move", help="your answer, SAN or UCI")
    parser.add_argument("--motif", help="filter by motif")
    parser.add_argument("--phase", help="filter by phase")
    parser.add_argument("--limit", type=int, default=25)
    args = parser.parse_args()

    conn = init_db(args.db)
    total = conn.execute("SELECT COUNT(*) FROM puzzles").fetchone()[0]

    if args.solve:
        if not args.move:
            print("--solve needs --move")
            return 2
        row, error = _row(conn, args.solve)
        if error:
            print(error)
            return 1
        correct, message = _solved(row, args.move)
        if correct:
            print(f"correct — {message}")
            return 0
        print(message)
        return 1

    if args.give_up:
        row, error = _row(conn, args.give_up)
        if error:
            print(error)
            return 1
        _show(row)
        print()
        print(f"solution: {row['solution_san']}")
        print(f"line:     {_san_line(row['fen'], row['line_uci'])}")
        return 0

    if args.show:
        if args.show == "random":
            row = _random(conn, args.motif, args.phase)
            if row is None:
                print("no puzzles match; run scripts/build_puzzles.py")
                return 1
        else:
            row, error = _row(conn, args.show)
            if error:
                print(error)
                return 1
        _show(row)
        return 0

    if total == 0:
        print("no puzzles yet — run scripts/build_puzzles.py")
        return 1

    clauses, params = [], []
    if args.motif:
        clauses.append("p.motif = ?")
        params.append(args.motif)
    if args.phase:
        clauses.append("p.phase = ?")
        params.append(args.phase)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT {COLUMNS} FROM puzzles p JOIN games g ON g.id = p.game_id "
        f"{where} ORDER BY p.gap_cp DESC, p.phase LIMIT ?",
        (*params, args.limit),
    ).fetchall()

    print(f"{total} puzzles in store, showing {len(rows)}")
    print(f"{'id':<12} {'phase':<10} {'motif':<16} {'gap':>5}  {'solution':<8} game")
    for row in rows:
        print(
            f"{row['id'][:12]:<12} {(row['phase'] or '-'):<10} "
            f"{(row['motif'] or '-'):<16} {row['gap_cp']:>5}  "
            f"{row['solution_san']:<8} {row['white']} vs {row['black']}"
        )
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
