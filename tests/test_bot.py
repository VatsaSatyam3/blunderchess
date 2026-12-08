"""Unit tests for the M7 player-replica bot.

Everything here is deterministic: the bot is a recipe over plies and blunders,
so no engine and no network is needed.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import chess  # noqa: E402

from blunderchess import service  # noqa: E402
from blunderchess.bot import (  # noqa: E402
    PlayerBot,
    bot_move,
    build_player_bot,
    explain_move,
)
from blunderchess.db import init_db  # noqa: E402

PLAYER = "SpartanV333"
START_KEY = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"
START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
AFTER_A4_KEY = (
    "rnbqkbnr/ppp1pppp/8/4P3/8/8/PPPPP1PP/RNBQKBNR b KQkq -"
)


class BotCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = init_db(Path(self.tmp.name) / "test.db")
        self.conn.execute(
            """
            INSERT INTO games (id, white, black, result, played_on, white_elo, black_elo, pgn)
            VALUES ('g1', ?, 'Rival', '1-0', '2026.01.01', 1500, 1600, '1. a4 e5')
            """,
            (PLAYER,),
        )
        self.conn.execute(
            """
            INSERT INTO positions (key, fen, piece_count, phase)
            VALUES (?, ?, 2, 'opening'), (?, ?, 3, 'opening')
            """,
            (START_KEY, START_FEN, AFTER_A4_KEY, "rnbqkbnr/ppp1pppp/8/4P3/8/8/PPPPP1PP/RNBQKBNR b KQkq - 0 2"),
        )
        self.conn.execute(
            """
            INSERT INTO plies (game_id, ply, move_no, side, san, uci, position_key)
            VALUES ('g1', 1, 1, 'w', 'a4', 'a2a4', ?), ('g1', 2, 1, 'b', 'e5', 'e7e5', ?)
            """,
            (START_KEY, AFTER_A4_KEY),
        )
        self.conn.execute(
            """
            INSERT INTO blunders (game_id, ply, kind, cost, san, uci, best_uci, phase)
            VALUES ('g1', 1, 'blunder', 300, 'a4', 'a2a4', 'e2e4', 'opening')
            """
        )
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_bot_is_built_from_the_players_games(self):
        bot = service.get_player_bot(self.conn, PLAYER)
        self.assertIsInstance(bot, PlayerBot)
        self.assertEqual(bot.player, PLAYER)
        self.assertGreaterEqual(bot.games, 1)
        self.assertIsNotNone(bot.rating)
        self.assertEqual(bot.book[START_KEY], "a2a4")
        self.assertIn(START_KEY, bot.blunder_moves)

    def test_bot_plays_the_blunder_when_it_knows_it(self):
        bot = service.get_player_bot(self.conn, PLAYER)

        def best(fen: str) -> str:
            return "e2e4"

        move = bot_move(bot, chess.Board(START_FEN), best)
        self.assertEqual(move.uci(), "a2a4")

    def test_replay_reports_the_blunder_the_bot_would_make(self):
        bot = service.get_player_bot(self.conn, PLAYER)

        def best(fen: str) -> str:
            return "e2e4"

        report = service.replay_player_bot(self.conn, bot, "g1", best)
        self.assertEqual(report["moves_checked"], 1)
        self.assertEqual(report["agreement"], 1.0)
        self.assertEqual(report["bot_blunders_replayed"], 1)
        self.assertTrue(report["moves"][0]["agreement"])

    def test_replay_of_unknown_game_raises(self):
        bot = service.get_player_bot(self.conn, PLAYER)

        def best(fen: str) -> str:
            return "e2e4"

        with self.assertRaises(LookupError):
            service.replay_player_bot(self.conn, bot, "nope", best)

    def test_explain_move_names_the_rule_that_chose_the_move(self):
        bot = service.get_player_bot(self.conn, PLAYER)

        def best(fen: str) -> str:
            return "e2e4"

        start = chess.Board(START_FEN)
        move, source = explain_move(bot, start, best)
        self.assertEqual(source, "blunder")
        self.assertEqual(move.uci(), "a2a4")

        unknown = chess.Board(
            "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"
        )
        _move, source = explain_move(bot, unknown, lambda fen: "e7e5")
        self.assertEqual(source, "engine")


if __name__ == "__main__":
    unittest.main()
