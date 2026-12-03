"""Unit tests for the M1 engine service (no network, no engine process)."""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import chess  # noqa: E402

from blunderchess import engine  # noqa: E402
from blunderchess.db import init_db  # noqa: E402
from blunderchess.ingest import position_key  # noqa: E402

START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"


class TestFormatScore(unittest.TestCase):
    def test_white_advantage(self):
        self.assertEqual(engine.format_score(engine.EvalLine(1, "e2e4", 24, None)), "+0.24")

    def test_black_advantage(self):
        self.assertEqual(engine.format_score(engine.EvalLine(1, "e2e4", -110, None)), "-1.10")

    def test_mate(self):
        self.assertEqual(engine.format_score(engine.EvalLine(1, "e2e4", None, 3)), "#3")


class TestParseCloud(unittest.TestCase):
    def test_parses_pvs(self):
        payload = {
            "depth": 34,
            "pvs": [
                {"moves": "e2e4 e7e5 g1f3", "cp": 20},
                {"moves": "d2d4 d7d5", "cp": 15},
            ],
        }
        result = engine.parse_cloud(payload, "k", 5)
        self.assertEqual(result.depth, 34)
        self.assertEqual(result.engine, "lichess-cloud")
        self.assertEqual(len(result.lines), 2)
        self.assertEqual(result.best.uci, "e2e4")
        self.assertEqual(result.best.score_cp, 20)

    def test_respects_multipv(self):
        payload = {"depth": 30, "pvs": [{"moves": "e2e4", "cp": 1}, {"moves": "d2d4", "cp": 2}]}
        self.assertEqual(len(engine.parse_cloud(payload, "k", 1).lines), 1)

    def test_mate_line(self):
        payload = {"depth": 30, "pvs": [{"moves": "h5h7", "mate": -2}]}
        line = engine.parse_cloud(payload, "k", 5).best
        self.assertIsNone(line.score_cp)
        self.assertEqual(line.mate_in, -2)

    def test_skips_empty_moves(self):
        payload = {"depth": 30, "pvs": [{"cp": 5}, {"moves": "e2e4", "cp": 1}]}
        result = engine.parse_cloud(payload, "k", 5)
        self.assertEqual(len(result.lines), 1)
        self.assertEqual(result.best.uci, "e2e4")


class TestCache(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = init_db(Path(self.tmp.name) / "test.db")
        # eval_lines references positions, so a position row is needed first.
        self.key = position_key(chess.Board(START))
        self.conn.execute(
            "INSERT INTO positions (key, fen, piece_count, phase) VALUES (?, ?, ?, ?)",
            (self.key, START, 32, "opening"),
        )
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_miss_when_empty(self):
        self.assertIsNone(engine.get_cached(self.conn, self.key, 10, 3))

    def test_store_then_hit(self):
        analysis = engine.Analysis(
            self.key,
            14,
            "stockfish",
            (
                engine.EvalLine(1, "e2e4", 24, None),
                engine.EvalLine(2, "d2d4", 19, None),
                engine.EvalLine(3, "g1f3", 12, None),
            ),
        )
        engine.store(self.conn, analysis)
        cached = engine.get_cached(self.conn, self.key, 10, 3)
        self.assertIsNotNone(cached)
        self.assertEqual(cached.engine, "stockfish")
        self.assertEqual(cached.best.uci, "e2e4")
        self.assertEqual(cached.best.score_cp, 24)

    def test_deeper_result_satisfies_shallower_request(self):
        analysis = engine.Analysis(
            self.key, 40, "lichess-cloud", (engine.EvalLine(1, "e2e4", 20, None),)
        )
        engine.store(self.conn, analysis)
        self.assertIsNotNone(engine.get_cached(self.conn, self.key, 14, 1))

    def test_insufficient_multipv_is_a_miss(self):
        analysis = engine.Analysis(
            self.key, 14, "stockfish", (engine.EvalLine(1, "e2e4", 24, None),)
        )
        engine.store(self.conn, analysis)
        self.assertIsNone(engine.get_cached(self.conn, self.key, 10, 3))


if __name__ == "__main__":
    unittest.main()
