"""Motif detection: turn a blunder into engine-checkable labels.

The rule from M1 still holds: no model guesses. Every tag here is derived from
the board with `python-chess`, so a motif is either true or it isn't.

Motifs in v1:

* **allowed mate**   — the cost is mate-level (MATE/2 or more).
* **hanging piece**  — after the move, the opponent can win a minor piece or
  better by capture, after a static exchange.
* **allowed fork**   — after the move, the opponent has a quiet move that
  attacks two valuable targets at once.
* **missed capture** — Stockfish's best move was a capture, and the move played
  was not that capture.

These are deliberately conservative. A wrong label is worse than a missing one:
it pollutes retrieval and the weakness report.
"""

from __future__ import annotations

import io

import chess
import chess.pgn

from blunderchess.blunders import MATE

VALUES = {
    chess.PAWN: 1,
    chess.KNIGHT: 3,
    chess.BISHOP: 3,
    chess.ROOK: 5,
    chess.QUEEN: 9,
    chess.KING: 100,
}


def _value(piece: chess.Piece | None) -> int:
    return VALUES.get(piece.piece_type, 0) if piece is not None else 0


def _see(board: chess.Board, square: chess.Square, side: bool) -> int:
    """Static exchange: what `side` nets by capturing on `square`.

    Greedy least-valuable-attacker, which is the standard approximation. A
    `side` that cannot capture nets zero, so the recursion naturally values
    defended pieces correctly: pawn takes knight defended by a pawn is worth
    two, not three.
    """
    attackers = board.attackers(side, square)
    if not attackers:
        return 0

    victim = _value(board.piece_at(square))
    for attacker_square in sorted(
        attackers, key=lambda candidate: _value(board.piece_at(candidate))
    ):
        move = chess.Move(attacker_square, square)
        if not board.is_legal(move):
            continue  # pinned, or a king stepping into an attack
        test = board.copy(stack=False)
        test.push(move)
        reply = _see(test, square, not side)
        return max(0, victim - reply)
    return 0


def capture_wins(board: chess.Board, min_victim: int = 1) -> bool:
    """Can the side to move win material with a capture right now?

    `min_victim` is the value of the piece being taken (pawn 1, minor 3,
    rook 5, queen 9). A cheap attacker taking an expensive, defended piece
    still counts, because the exchange is profitable.
    """
    for move in board.legal_moves:
        if not board.is_capture(move):
            continue

        if board.is_en_passant(move):
            if (
                min_victim <= 1
                and not board.attackers(not board.turn, move.to_square)
            ):
                return True
            continue

        victim = board.piece_at(move.to_square)
        if victim is None or _value(victim) < min_victim:
            continue
        if _see(board, move.to_square, board.turn) > 0:
            return True

    return False


def fork_available(board: chess.Board) -> bool:
    """Can the side to move attack two *winnable* targets with one quiet move?

    Merely attacking two pieces is not a fork — a move that touches two defended
    pawns wins nothing, and a static scan finds one in almost every position.
    A target only counts when it is undefended (or the move gives check, so the
    king must respond and the piece falls).
    """
    color = board.turn
    for move in board.legal_moves:
        if board.is_capture(move):
            continue
        test = board.copy(stack=False)
        test.push(move)
        if test.piece_at(move.to_square) is None:
            continue

        winnable = 0
        for square in test.attacks(move.to_square):
            target = test.piece_at(square)
            if target is None or target.color == color:
                continue
            if target.piece_type == chess.KING or _value(target) < 3:
                continue
            if not test.attackers(target.color, square):
                winnable += 1

        if winnable >= 2 or (test.is_check() and winnable >= 1):
            return True
    return False


def detect_motifs(
    before: chess.Board,
    played: chess.Move,
    cost: int,
    best_uci: str | None = None,
) -> list[str]:
    """Label one flagged move. `before` is the position the mover faced."""
    motifs: set[str] = set()

    if cost >= MATE // 2:
        motifs.add("allowed mate")

    after = before.copy(stack=False)
    after.push(played)

    if capture_wins(after, min_victim=3):
        motifs.add("hanging piece")

    if best_uci:
        try:
            best = chess.Move.from_uci(best_uci)
        except ValueError:
            best = None
        if (
            best is not None
            and best in before.legal_moves
            and before.is_capture(best)
            and played != best
        ):
            motifs.add("missed capture")

    if fork_available(after):
        motifs.add("allowed fork")

    return sorted(motifs)


def replay(pgn: str) -> list[chess.Board]:
    """Boards before each ply: result[0] is the start, result[n] after n plies."""
    game = chess.pgn.read_game(io.StringIO(pgn))
    if game is None:
        return []
    boards = [game.board()]
    board = game.board()
    for move in game.mainline_moves():
        board.push(move)
        boards.append(board.copy())
    return boards
