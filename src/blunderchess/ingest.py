"""Parse PGN games into the canonical position store.

Every game is reduced to a sequence of plies. Each ply points at the position it
reached, and each position is stored once per distinct structure. The move
order that produced a position is kept in `plies`; the structure itself lives in
`positions`, so two different openings that transpose into the same middle game
share one row.
"""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

import chess
import chess.pgn

OPENING_MAX_MOVE = 15
ENDGAME_MAX_PIECES = 12


def position_key(board: chess.Board) -> str:
    """Board, side to move, castling rights and en passant square.

    The half-move and full-move clocks are dropped on purpose: the same
    structure must produce the same key regardless of how slowly it was reached.
    """
    return " ".join(board.fen().split()[:4])


def phase_for(board: chess.Board) -> str:
    """Coarse game phase, used later to bucket blunders by where they happen."""
    pieces = len(board.piece_map())
    if pieces <= ENDGAME_MAX_PIECES:
        return "endgame"
    if board.fullmove_number <= OPENING_MAX_MOVE:
        return "opening"
    return "middlegame"


def game_id(game: chess.pgn.Game) -> str:
    """Stable 16-char id from the headers plus the move list.

    Re-ingesting the same file must not create a second row, and the id must not
    change when the PGN is reformatted with the same content.
    """
    headers = game.headers
    head = "|".join(
        headers.get(name, "")
        for name in ("Event", "Site", "Date", "Round", "White", "Black", "Result")
    )
    moves = " ".join(move.uci() for move in game.mainline_moves())
    return hashlib.sha256(f"{head}|{moves}".encode()).hexdigest()[:16]


def _int(value: str | None) -> int | None:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


@dataclass
class IngestStats:
    """What one ingest run actually changed."""

    games: int = 0
    plies: int = 0
    positions: int = 0
    skipped: int = 0
    ids: list[str] = field(default_factory=list)


def ingest_pgn(path: Path | str, conn: sqlite3.Connection) -> IngestStats:
    """Read every game in a PGN file into the store. Safe to run twice."""
    stats = IngestStats()
    with open(path, encoding="utf-8") as handle:
        while True:
            game = chess.pgn.read_game(handle)
            if game is None:
                break
            if game.errors or not any(True for _ in game.mainline_moves()):
                stats.skipped += 1
                continue
            _store_game(game, conn, stats)
    conn.commit()
    stats.ids = list(dict.fromkeys(stats.ids))
    return stats


def _store_game(
    game: chess.pgn.Game, conn: sqlite3.Connection, stats: IngestStats
) -> None:
    gid = game_id(game)
    stats.ids.append(gid)
    if conn.execute("SELECT 1 FROM games WHERE id = ?", (gid,)).fetchone():
        stats.skipped += 1
        return

    headers = game.headers
    conn.execute(
        """
        INSERT INTO games (id, event, site, played_on, round, white, black, result,
                           white_elo, black_elo, time_control, eco, pgn)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            gid,
            headers.get("Event"),
            headers.get("Site"),
            headers.get("Date"),
            headers.get("Round"),
            headers.get("White"),
            headers.get("Black"),
            headers.get("Result"),
            _int(headers.get("WhiteElo")),
            _int(headers.get("BlackElo")),
            headers.get("TimeControl"),
            headers.get("ECO"),
            str(game),
        ),
    )

    board = game.board()
    ply = 0
    for move in game.mainline_moves():
        ply += 1
        san = board.san(move)
        board.push(move)
        key = position_key(board)

        cursor = conn.execute(
            "INSERT OR IGNORE INTO positions (key, fen, piece_count, phase) VALUES (?, ?, ?, ?)",
            (key, board.fen(), len(board.piece_map()), phase_for(board)),
        )
        stats.positions += cursor.rowcount

        conn.execute(
            """
            INSERT INTO plies (game_id, ply, move_no, side, san, uci, position_key)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                gid,
                ply,
                (ply + 1) // 2,
                "w" if ply % 2 else "b",
                san,
                move.uci(),
                key,
            ),
        )
        stats.plies += 1

    stats.games += 1
