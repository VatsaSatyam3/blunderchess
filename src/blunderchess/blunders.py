"""Turn cached engine evaluations into a ranked list of mistakes.

The rule is one line:

    cost = score_before + score_after

Both scores are stored from the side-to-move point of view, and after your move
it is the opponent's turn, so their score is your negative. Adding is the same
as subtracting your own.

A positive cost means you gave ground. How much decides what we call it.
"""

from __future__ import annotations

import io
import sqlite3
from dataclasses import dataclass

import chess
import chess.pgn

from blunderchess import engine
from blunderchess.ingest import phase_for

MATE = 10_000

INACCURACY_COST = 50
MISTAKE_COST = 150
BLUNDER_COST = 300


@dataclass(frozen=True)
class Mistake:
    ply: int
    move_no: int
    side: str
    san: str
    uci: str
    best_uci: str | None
    cost: int
    kind: str
    phase: str


def to_cp(line: engine.EvalLine) -> int:
    """Map an engine line to centipawns, folding mate into a large number."""
    if line.mate_in is not None:
        if line.mate_in > 0:
            return MATE - abs(line.mate_in)
        return -MATE + abs(line.mate_in)
    return line.score_cp or 0


def measure(score_before: int, score_after: int) -> int:
    """Centipawns lost by the player who just moved."""
    return score_before + score_after


def classify(cost: int) -> str | None:
    """Name the mistake, or None when the move was acceptable."""
    if cost >= BLUNDER_COST:
        return "blunder"
    if cost >= MISTAKE_COST:
        return "mistake"
    if cost >= INACCURACY_COST:
        return "inaccuracy"
    return None


def cost_label(cost: int) -> str:
    """Human-readable cost. Mate swings are not '91 pawns'."""
    if cost >= MATE // 2:
        return "a forced mate"
    return f"{cost / 100:.2f} pawns"


def position_score(
    conn: sqlite3.Connection,
    board: chess.Board,
    depth: int,
    handle: chess.engine.SimpleEngine | None = None,
) -> int:
    """Score of a position from the side to move, handling terminal states."""
    if board.is_checkmate():
        return -MATE  # the side to move has been mated
    if board.is_stalemate() or board.is_insufficient_material():
        return 0
    analysis = engine.analyse(
        conn, board.fen(), depth=depth, multipv=1, handle=handle
    )
    return to_cp(analysis.best) if analysis.best else 0


def analyse_game(
    conn: sqlite3.Connection,
    game_id: str,
    depth: int = 12,
    handle: chess.engine.SimpleEngine | None = None,
) -> list[Mistake]:
    """Replay one stored game and return every move that lost ground."""
    row = conn.execute("SELECT pgn FROM games WHERE id = ?", (game_id,)).fetchone()
    if row is None:
        raise KeyError(f"no game with id {game_id}")

    game = chess.pgn.read_game(io.StringIO(row["pgn"]))
    if game is None:
        return []

    board = game.board()
    mistakes: list[Mistake] = []
    ply = 0

    for move in game.mainline_moves():
        ply += 1
        before = engine.analyse(
            conn, board.fen(), depth=depth, multipv=1, handle=handle
        )
        score_before = to_cp(before.best) if before.best else 0
        best_uci = before.best.uci if before.best else None

        san = board.san(move)
        board.push(move)
        score_after = position_score(conn, board, depth, handle)

        cost = measure(score_before, score_after)
        kind = classify(cost)
        if kind is None:
            continue
        mistakes.append(
            Mistake(
                ply=ply,
                move_no=(ply + 1) // 2,
                side="w" if ply % 2 else "b",
                san=san,
                uci=move.uci(),
                best_uci=best_uci,
                cost=cost,
                kind=kind,
                phase=phase_for(board),
            )
        )

    return mistakes


def save(conn: sqlite3.Connection, game_id: str, mistakes: list[Mistake]) -> None:
    """Replace the stored mistakes for one game."""
    conn.execute("DELETE FROM blunders WHERE game_id = ?", (game_id,))
    conn.executemany(
        """
        INSERT INTO blunders (game_id, ply, kind, cost, san, uci, best_uci, phase)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (game_id, m.ply, m.kind, m.cost, m.san, m.uci, m.best_uci, m.phase)
            for m in mistakes
        ],
    )
    conn.commit()
