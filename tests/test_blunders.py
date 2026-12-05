"""Unit tests for M2 blunder detection."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from blunderchess import blunders, engine  # noqa: E402
from blunderchess.db import init_db  # noqa: E402

import chess.engine  # noqa: E402

SAMPLE = ROOT / "data" / "pgn" / "sample.pgn"


class TestToCp(unittest.TestCase):
    def test_normal_score(self):
        self.assertEqual(blunders.to_cp(engine.EvalLine(1, "e2e4", 24, None)), 24)

    def test_mate_for_side_to_move(self):
        self.assertEqual(blunders.to_cp(engine.EvalLine(1, "e2e4", None, 3)), 9997)

    def test_mate_against_side_to_move(self):
        self.assertEqual(blunders.to_cp(engine.EvalLine(1, "e2e4", None, -2)), -9998)

    def test_none_score_is_zero(self):
        self.assertEqual(blunders.to_cp(engine.EvalLine(1, "e2e4", None, None)), 0)


class TestMeasure(unittest.TestCase):
    def test_even_trade_costs_nothing(self):
        self.assertEqual(blunders.measure(20, -20), 0)

    def test_dropping_a_pawn(self):
        self.assertEqual(blunders.measure(30, 70), 100)

    def test_winning_material_is_negative(self):
        self.assertEqual(blunders.measure(-20, -120), -140)

    def test_getting_mated_is_huge(self):
        self.assertGreater(blunders.measure(0, blunders.MATE), 9000)


class TestClassify(unittest.TestCase):
    def test_below_inaccuracy(self):
        self.assertIsNone(blunders.classify(49))

    def test_inaccuracy_boundary(self):
        self.assertEqual(blunders.classify(50), "inaccuracy")

    def test_inaccuracy_range(self):
        self.assertEqual(blunders.classify(149), "inaccuracy")

    def test_mistake_boundary(self):
        self.assertEqual(blunders.classify(150), "mistake")

    def test_blunder_boundary(self):
        self.assertEqual(blunders.classify(300), "blunder")

    def test_negative_cost_is_fine(self):
        self.assertIsNone(blunders.classify(-200))


class TestCostLabel(unittest.TestCase):
    def test_normal_cost_reads_as_pawns(self):
        self.assertEqual(blunders.cost_label(194), "1.94 pawns")

    def test_mate_swing_is_not_a_pawn_count(self):
        self.assertEqual(blunders.cost_label(9997), "a forced mate")

    def test_large_but_mortal_cost_stays_pawns(self):
        self.assertEqual(blunders.cost_label(4999), "49.99 pawns")


@unittest.skipUnless(engine.find_engine(), "stockfish is not installed")
class TestAnalyseGame(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = init_db(Path(self.tmp.name) / "test.db")
        from blunderchess.ingest import ingest_pgn

        ingest_pgn(SAMPLE, self.conn)
        self.game_id = self.conn.execute("SELECT id FROM games").fetchone()["id"]

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_returns_list_of_mistakes(self):
        result = blunders.analyse_game(self.conn, self.game_id, depth=6)
        self.assertIsInstance(result, list)
        for mistake in result:
            self.assertIn(mistake.kind, ("inaccuracy", "mistake", "blunder"))
            self.assertGreaterEqual(mistake.ply, 1)
            self.assertLessEqual(mistake.ply, 10)

    def test_save_round_trip(self):
        result = blunders.analyse_game(self.conn, self.game_id, depth=6)
        blunders.save(self.conn, self.game_id, result)
        stored = self.conn.execute(
            "SELECT COUNT(*) FROM blunders WHERE game_id = ?", (self.game_id,)
        ).fetchone()[0]
        self.assertEqual(stored, len(result))

    def test_unknown_game_raises(self):
        with self.assertRaises(KeyError):
            blunders.analyse_game(self.conn, "does-not-exist", depth=6)

    def test_reused_engine_handle_gives_the_same_answer(self):
        path = engine.find_engine()
        with chess.engine.SimpleEngine.popen_uci(path) as handle:
            with_handle = blunders.analyse_game(
                self.conn, self.game_id, depth=6, handle=handle
            )
        with_process = blunders.analyse_game(self.conn, self.game_id, depth=6)
        self.assertEqual(
            [(m.ply, m.uci, m.cost) for m in with_handle],
            [(m.ply, m.uci, m.cost) for m in with_process],
        )


if __name__ == "__main__":
    unittest.main()
