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


# Filled glyphs for both colours; CSS colours the glyph white or black. Solid
# shapes render more consistently than the hollow white-piece codepoints.
GLYPHS = {
    chess.PAWN: "♟",
    chess.KNIGHT: "♞",
    chess.BISHOP: "♝",
    chess.ROOK: "♜",
    chess.QUEEN: "♛",
    chess.KING: "♚",
}
NAMES = {
    chess.PAWN: "pawn",
    chess.KNIGHT: "knight",
    chess.BISHOP: "bishop",
    chess.ROOK: "rook",
    chess.QUEEN: "queen",
    chess.KING: "king",
}


def board_squares(fen: str, flip: bool | None = None) -> dict:
    """64 squares in display order, ready for a server-rendered board.

    `flip=None` puts the side to move at the bottom, which is what a solver
    expects. The returned `flipped` flag is also handed to the client so it can
    redraw without re-parsing a FEN.
    """
    board = chess.Board(fen)
    flipped = (not board.turn) if flip is None else flip
    ranks = range(1, 9) if flipped else range(8, 0, -1)
    files = range(7, -1, -1) if flipped else range(0, 8)
    squares = []
    for rank in ranks:
        for file_index in files:
            square = chess.square(file_index, rank - 1)
            piece = board.piece_at(square)
            squares.append(
                {
                    "name": chess.square_name(square),
                    "dark": (file_index + rank) % 2 == 0,
                    "glyph": GLYPHS.get(piece.piece_type, "") if piece else "",
                    "color": (
                        ("white" if piece.color else "black") if piece else None
                    ),
                    "type": NAMES.get(piece.piece_type) if piece else None,
                }
            )
    return {"squares": squares, "flipped": flipped, "turn": side_to_move(fen)}
