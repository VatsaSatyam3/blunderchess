"""Tests for the service layer shared by the MCP server and the CLIs.

No Stockfish, no MiniLM: engine calls are patched and retrieval is faked, so
these tests describe the contract, not the corpus.
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from blunderchess import engine, search, service  # noqa: E402
from blunderchess.db import init_db  # noqa: E402

FEN = "4k3/8/8/8/8/8/4P3/4K3 w - - 0 1"
PUZZLE_ID = "abc123def0"


class ServiceCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = init_db(Path(self.tmp.name) / "test.db")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute(
            """
            INSERT INTO games (id, white, black, result, played_on, eco, pgn)
            VALUES ('g1', 'Me', 'Them', '1-0', '2026.01.01', 'C20', '1. e4 e5')
            """
        )
        self.conn.executemany(
            """
            INSERT INTO blunders
                (game_id, ply, kind, cost, san, uci, best_uci, phase)
            VALUES ('g1', ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (1, "blunder", 500, "Nf3", "g1f3", "d2d4", "opening"),
                (2, "mistake", 200, "Nc6", "b8c6", "g8f6", "opening"),
            ],
        )
        self.conn.executemany(
            "INSERT INTO blunder_motifs (game_id, ply, motif) VALUES ('g1', ?, ?)",
            [(1, "hanging piece"), (1, "allowed fork"), (2, "hanging piece")],
        )
        self.conn.execute(
            """
            INSERT INTO puzzles
                (id, game_id, ply, fen, solution_uci, solution_san, line_uci,
                 gap_cp, mate_in, motif, phase)
            VALUES (?, 'g1', 3, ?, 'e2e4', 'e4', 'e2e4 e8d8',
                    300, NULL, 'hanging piece', 'endgame')
            """,
            (PUZZLE_ID, FEN),
        )
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()


class TestAnalyze(ServiceCase):
    def test_lines_are_validated_and_rendered_as_san(self):
        fake = engine.Analysis(
            FEN,
            16,
            "fake",
            (
                engine.EvalLine(1, "e2e4", 40, None),
                engine.EvalLine(2, "e1f1", -120, None),
            ),
        )
        with mock.patch.object(service.engine, "analyse", return_value=fake):
            result = service.analyze_position(self.conn, FEN, depth=16)
        self.assertEqual(result["depth"], 16)
        self.assertEqual(result["side_to_move"], "white")
        self.assertEqual(result["lines"][0]["san"], "e4")
        self.assertEqual(result["lines"][0]["score"], "+0.40")
        self.assertEqual(result["lines"][1]["san"], "Kf1")

    def test_bad_depth_is_rejected_before_the_engine(self):
        with mock.patch.object(service.engine, "analyse") as analyse:
            with self.assertRaises(ValueError):
                service.analyze_position(self.conn, FEN, depth=40)
        analyse.assert_not_called()

    def test_invalid_fen_is_rejected(self):
        with self.assertRaises(ValueError):
            service.analyze_position(self.conn, "not a fen")


class TestSearchWiring(ServiceCase):
    def test_results_are_plain_dictionaries(self):
        hit = search.Hit(
            doc_id="g1:1",
            score=0.9,
            text="Opening blunder: a hanging piece",
            fen=FEN,
            kind="blunder",
            phase="opening",
            cost=500,
            san="Nf3",
            best_uci="d2d4",
            game_id="g1",
            ply=1,
            played_on="2026.01.01",
            white="Me",
            black="Them",
            result="1-0",
        )
        with mock.patch.object(service.search_mod, "search", return_value=[hit]):
            rows = service.search_blunders(self.conn, "hanging piece", k=3)
        self.assertEqual(rows[0]["doc_id"], "g1:1")
        self.assertEqual(rows[0]["fen"], FEN)
        self.assertIsInstance(rows[0], dict)

    def test_bad_mode_and_blank_query(self):
        with self.assertRaises(ValueError):
            service.search_blunders(self.conn, "fork", mode="magic")
        with self.assertRaises(ValueError):
            service.search_blunders(self.conn, "  ")


class TestWeaknesses(ServiceCase):
    def test_profile_aggregates_motifs_and_sides(self):
        result = service.get_weaknesses(self.conn, user="Me")
        # "Me" is White, so only the odd-ply move counts.
        self.assertEqual(result["total"], 1)
        motifs = {bucket["label"]: bucket for bucket in result["motifs"]}
        self.assertEqual(set(motifs), {"hanging piece", "allowed fork"})
        self.assertEqual(motifs["hanging piece"]["count"], 1)
        self.assertEqual(result["sides"][0]["label"], "white")


class TestPuzzles(ServiceCase):
    def test_next_puzzle_never_leaks_the_solution(self):
        puzzle = service.next_puzzle(self.conn)
        self.assertEqual(puzzle["id"], PUZZLE_ID)
        self.assertEqual(puzzle["game"]["white"], "Me")
        self.assertNotIn("solution", puzzle)
        self.assertNotIn("line_uci", puzzle)
        self.assertIsNone(puzzle["hint"])

    def test_hint_reveals_the_motif_only(self):
        puzzle = service.next_puzzle(self.conn, hint=True)
        self.assertEqual(puzzle["hint"], "hanging piece")
        self.assertNotIn("solution", puzzle)

    def test_motif_filter_and_unknown_filter(self):
        self.assertEqual(
            service.next_puzzle(self.conn, motif="hanging piece")["id"], PUZZLE_ID
        )
        with self.assertRaises(LookupError):
            service.next_puzzle(self.conn, motif="nonexistent")

    def test_solved_puzzles_are_deprioritised_but_not_hidden(self):
        service.check_move(self.conn, PUZZLE_ID, "e4")
        puzzle = service.next_puzzle(self.conn)
        self.assertEqual(puzzle["id"], PUZZLE_ID)
        self.assertTrue(puzzle["seen"])

    def test_exclude_is_ignored_when_it_starves_the_pool(self):
        puzzle = service.next_puzzle(self.conn, exclude=[PUZZLE_ID])
        self.assertEqual(puzzle["id"], PUZZLE_ID)

    def test_list_omits_solutions(self):
        rows = service.list_puzzles(self.conn)
        self.assertEqual(len(rows), 1)
        self.assertNotIn("solution", rows[0])

    def test_get_puzzle_reveals_only_on_request(self):
        hidden = service.get_puzzle(self.conn, PUZZLE_ID[:4])
        self.assertNotIn("solution", hidden)
        shown = service.get_puzzle(self.conn, PUZZLE_ID[:4], reveal=True)
        self.assertEqual(shown["solution"], "e4")
        self.assertEqual(shown["line_san"], "1. e4 Kd8")

    def test_ambiguous_prefix_is_an_error(self):
        self.conn.execute(
            """
            INSERT INTO puzzles
                (id, game_id, ply, fen, solution_uci, solution_san, line_uci,
                 gap_cp, mate_in, motif, phase)
            VALUES ('abc9999999', 'g1', 3, ?, 'e2e4', 'e4', 'e2e4 e8d8',
                    200, NULL, NULL, 'endgame')
            """,
            (FEN,),
        )
        self.conn.commit()
        with self.assertRaises(ValueError) as ctx:
            service.get_puzzle(self.conn, "abc")
        self.assertIn("more specific", str(ctx.exception))


class TestCheckMove(ServiceCase):
    def test_san_and_uci_are_both_correct(self):
        for move in ("e4", "e2e4"):
            result = service.check_move(self.conn, PUZZLE_ID, move)
            self.assertTrue(result["correct"])
            self.assertEqual(result["line_san"], "1. e4 Kd8")

    def test_wrong_move_hides_the_solution(self):
        result = service.check_move(self.conn, PUZZLE_ID, "Kf1")
        self.assertFalse(result["correct"])
        self.assertNotIn("solution", result)
        self.assertIn("not the engine", result["message"])

    def test_illegal_and_unparseable_moves_are_errors(self):
        with self.assertRaises(ValueError):
            service.check_move(self.conn, PUZZLE_ID, "Qh8")
        with self.assertRaises(ValueError):
            service.check_move(self.conn, PUZZLE_ID, "nonsense")

    def test_record_false_leaves_no_history(self):
        service.check_move(self.conn, PUZZLE_ID, "e4", record=False)
        self.assertEqual(service.get_progress(self.conn)["attempts"], 0)

    def test_give_up_records_an_incorrect_attempt(self):
        revealed = service.give_up(self.conn, PUZZLE_ID)
        self.assertEqual(revealed["solution"], "e4")
        stats = service.get_progress(self.conn)
        self.assertEqual(stats["attempts"], 1)
        self.assertEqual(stats["solved"], 0)


class TestProgress(ServiceCase):
    def test_counts_and_accuracy(self):
        service.check_move(self.conn, PUZZLE_ID, "Kf1")
        service.check_move(self.conn, PUZZLE_ID, "e4")
        stats = service.get_progress(self.conn)
        self.assertEqual(stats["puzzles"], 1)
        self.assertEqual(stats["attempts"], 2)
        self.assertEqual(stats["correct"], 1)
        self.assertEqual(stats["accuracy"], 0.5)
        self.assertEqual(stats["solved"], 1)
        self.assertEqual(stats["remaining"], 0)

    def test_empty_store_has_zero_accuracy(self):
        self.conn.execute("DELETE FROM drill_attempts")
        stats = service.get_progress(self.conn)
        self.assertEqual(stats["accuracy"], 0.0)


if __name__ == "__main__":
    unittest.main()
