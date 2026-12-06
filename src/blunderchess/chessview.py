"""Board and line formatting shared by the CLIs and the drill loop.

Kept separate from the service layer so tools can return data while terminals
decide how to draw it.
"""

from __future__ import annotations

import chess


def san_line(fen: str, line_uci: str) -> str:
    """Render a UCI principal variation as numbered SAN: '1. e4 e5 2. Nf3'."""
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


def board_text(fen: str, perspective: bool | None = None) -> str:
    """ASCII/Unicode board. `perspective` is the side at the bottom."""
    board = chess.Board(fen)
    invert = not board.turn if perspective is None else not perspective
    return board.unicode(
        invert_color=invert, borders=True, empty_square="."
    )


def side_to_move(fen: str) -> str:
    return "white" if chess.Board(fen).turn else "black"
