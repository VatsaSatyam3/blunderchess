"""The player-replica bot (M7).

A bot that plays like a real player is not a policy network. It is a recipe:

1. **Opening book** — the moves the player actually played in each structure,
   keyed by the normalised FEN of the position before the move.
2. **Error injection** — at positions where the player blundered, play *their*
   move, not the engine's best.
3. **Departure** — positions outside the book play the engine's best move.

The bot is a pure function over a board and a player profile. No model, no
training, no randomness: the same input gives the same move.
"""

from __future__ import annotations

import io
import sqlite3
from dataclasses import dataclass

import chess
import chess.pgn


def fen_key(fen: str) -> str:
    """Position key: board + turn + castling + ep, with move clocks dropped."""
    parts = fen.split()
    return f"{parts[0]} {parts[1]} {parts[2]} {parts[3]}"


@dataclass(frozen=True)
class PlayerBot:
    player: str
    games: int
    rating: float | None
    book: dict[str, str]
    blunder_moves: dict[str, dict]


def _history(game) -> list[tuple[str, str, str]]:
    """(side, uci, position_key-before-the-move) for the mainline moves."""
    board = game.board()
    boards = [board.copy()]
    for move in game.mainline_moves():
        board.push(move)
        boards.append(board.copy())
    history = []
    for index, move in enumerate(game.mainline_moves()):
        before = boards[index]
        side = "w" if before.turn else "b"
        history.append((side, move.uci(), fen_key(before.fen())))
    return history


def build_player_bot(conn: sqlite3.Connection, player: str) -> PlayerBot:
    """Derive a bot from the player's own games, plies and blunders."""
    games = conn.execute(
        """
        SELECT id, white, black, white_elo, black_elo, played_on, result, pgn
        FROM games
        WHERE white = ? OR black = ? ORDER BY played_on
        """,
        (player, player),
    ).fetchall()
    opponent_ratings = [
        (row["black_elo"] if row["white"] == player else row["white_elo"])
        for row in games
        if (row["white_elo"] is not None or row["black_elo"] is not None)
    ]
    rating = (
        float(sum(opponent_ratings) / len(opponent_ratings))
        if opponent_ratings
        else None
    )

    book: dict[str, str] = {}
    blunder_moves: dict[str, dict] = {}
    histories: dict[str, list[tuple[str, str, str]]] = {}

    for game_row in games:
        game = chess.pgn.read_game(io.StringIO(game_row["pgn"]))
        if game is None:
            continue
        history = _history(game)
        histories[game_row["id"]] = history
        player_side = "w" if game_row["white"] == player else "b"
        for side, uci, key in history:
            if side == player_side:
                book[key] = uci

    # One query for every flag, then map each to the position before the move.
    for blunder in conn.execute(
        """
        SELECT b.game_id AS game_id, b.ply AS ply, b.kind AS kind, b.cost AS cost,
               b.san AS san, b.uci AS uci, b.best_uci AS best_uci, b.phase AS phase,
               g.white AS white, g.black AS black
        FROM blunders b
        JOIN games g ON g.id = b.game_id
        WHERE g.white = ? OR g.black = ?
        """,
        (player, player),
    ):
        if blunder["kind"] not in ("mistake", "blunder"):
            continue
        history = histories.get(blunder["game_id"])
        if not history or blunder["ply"] > len(history):
            continue
        side, _uci, key = history[blunder["ply"] - 1]
        player_side = "w" if blunder["white"] == player else "b"
        if side != player_side:
            continue
        blunder_moves[key] = {
            "game_id": blunder["game_id"],
            "ply": blunder["ply"],
            "kind": blunder["kind"],
            "cost": blunder["cost"],
            "san": blunder["san"],
            "uci": blunder["uci"],
            "best_uci": blunder["best_uci"],
            "phase": blunder["phase"],
        }

    return PlayerBot(
        player=player,
        games=len(games),
        rating=rating,
        book=book,
        blunder_moves=blunder_moves,
    )


def explain_move(
    bot: PlayerBot, board: chess.Board, best_move_fn
) -> tuple[chess.Move, str]:
    """The move the bot plays, plus which rule chose it.

    The source is one of `"blunder"` (error injection), `"book"` (their own
    repertoire) or `"engine"` (departure). Naming the rule is what lets the UI
    show why a move looks like the player instead of asserting it.
    """
    key = fen_key(board.fen())
    known = bot.blunder_moves.get(key)
    if known is not None and known["uci"]:
        move = chess.Move.from_uci(known["uci"])
        if move in board.legal_moves:
            return move, "blunder"
    if key in bot.book:
        move = chess.Move.from_uci(bot.book[key])
        if move in board.legal_moves:
            return move, "book"
    return chess.Move.from_uci(best_move_fn(board.fen())), "engine"


def bot_move(bot: PlayerBot, board: chess.Board, best_move_fn) -> chess.Move:
    """The move the bot plays at `board`.

    `best_move_fn(fen) -> uci` is injectable so tests never need the engine.
    """
    move, _source = explain_move(bot, board, best_move_fn)
    return move


def replay_player_bot(
    conn: sqlite3.Connection, bot: PlayerBot, game_id: str, best_move_fn
) -> dict:
    """Walk a real game the player played and record what the bot would do."""
    game = conn.execute("SELECT * FROM games WHERE id = ?", (game_id,)).fetchone()
    if game is None:
        raise LookupError(f"no game starts with {game_id}")
    game_obj = chess.pgn.read_game(io.StringIO(game["pgn"]))
    if game_obj is None:
        raise LookupError(f"unreadable pgn for {game_id}")

    history = _history(game_obj)
    moves = []
    agreement = 0.0
    checked = 0
    bot_blunders = 0
    boards = []
    board = game_obj.board()
    boards.append(board.copy())
    for move in game_obj.mainline_moves():
        board.push(move)
        boards.append(board.copy())

    for index, (side, uci, key) in enumerate(history):
        board = boards[index]
        expected = chess.Move.from_uci(uci)
        played = bot_move(bot, board, best_move_fn)
        if side == ("w" if game["white"] == bot.player else "b"):
            checked += 1
            if played == expected:
                agreement += 1.0
            bl = bot.blunder_moves.get(key)
            if (
                bl is not None
                and bl["kind"] in ("mistake", "blunder")
                and played == expected
            ):
                bot_blunders += 1
        moves.append(
            {
                "ply": index + 1,
                "san": board.san(expected),
                "uci": uci,
                "bot_uci": played.uci(),
                "agreement": played == expected,
            }
        )

    return {
        "game_id": game_id,
        "player": bot.player,
        "moves_checked": checked,
        "agreement": agreement / checked if checked else 0.0,
        "bot_blunders_replayed": bot_blunders,
        "moves": moves,
    }
