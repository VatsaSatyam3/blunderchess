"""Unit tests for the SQL-labelled retrieval eval (no embeddings needed)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from blunderchess import evaluation  # noqa: E402
from blunderchess.db import init_db  # noqa: E402

SAMPLE = ROOT / "data" / "pgn" / "sample.pgn"


def seed(conn) -> None:
    conn.execute(
        """
        INSERT INTO games (id, white, black, result, played_on, eco, pgn)
        VALUES ('g1', 'Sample White', 'Sample Black', '1-0', '2026.01.01', 'C70', ?)
        """,
        (SAMPLE.read_text(),),
    )
    for ply, phase, text in (
        (3, "endgame", "blunder by White in the endgame"),
        (10, "opening", "blunder by Black in the opening"),
    ):
        conn.execute(
            """
            INSERT INTO blunders (game_id, ply, kind, cost, san, uci, best_uci, phase)
            VALUES ('g1', ?, 'blunder', 400, 'x', 'a1a2', NULL, ?)
            """,
            (ply, phase),
        )
        doc_id = f"g1:{ply:03d}"
        conn.execute(
            "INSERT INTO documents (doc_id, game_id, ply, text, fen) VALUES (?, 'g1', ?, ?, '')",
            (doc_id, ply, text),
        )
        conn.execute(
            "INSERT INTO documents_fts (doc_id, text) VALUES (?, ?)", (doc_id, text)
        )
    conn.commit()


class TestScoreRanking(unittest.TestCase):
    def test_perfect_ranking(self):
        metrics = evaluation.score_ranking(["a", "b"], {"a", "b"}, k=10)
        self.assertEqual(metrics["recall"], 1.0)
        self.assertEqual(metrics["precision"], 1.0)
        self.assertEqual(metrics["hit"], 1.0)
        self.assertEqual(metrics["mrr"], 1.0)

    def test_mrr_uses_the_first_relevant_position(self):
        metrics = evaluation.score_ranking(["x", "a"], {"a"}, k=10)
        self.assertEqual(metrics["mrr"], 0.5)
        self.assertEqual(metrics["precision"], 0.5)

    def test_everything_missing(self):
        metrics = evaluation.score_ranking(["x", "y"], {"a"}, k=10)
        self.assertEqual(metrics["recall"], 0.0)
        self.assertEqual(metrics["hit"], 0.0)
        self.assertEqual(metrics["mrr"], 0.0)

    def test_recall_is_capped_by_k(self):
        metrics = evaluation.score_ranking(["a"], {"a", "b", "c"}, k=1)
        self.assertAlmostEqual(metrics["recall"], 1 / 3)

    def test_empty_ranking(self):
        metrics = evaluation.score_ranking([], {"a"}, k=10)
        self.assertEqual(metrics["precision"], 0.0)


class TestRelevantDocs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = init_db(Path(self.tmp.name) / "test.db")
        seed(self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_predicate_selects_the_right_documents(self):
        case = evaluation.Case(
            "endgame blunders", "b.phase = 'endgame' AND b.kind = 'blunder'"
        )
        self.assertEqual(evaluation.relevant_doc_ids(self.conn, case), {"g1:003"})

    def test_evaluate_scores_a_keyword_only_mode(self):
        cases = [
            evaluation.Case(
                "endgame blunders", "b.phase = 'endgame' AND b.kind = 'blunder'"
            )
        ]
        modes = {"keyword": {"use_keyword": True, "use_vector": False, "rerank": False}}
        used, results = evaluation.evaluate(self.conn, cases=cases, modes=modes)
        self.assertEqual(len(used), 1)
        self.assertEqual(results["keyword"][0]["recall"], 1.0)

    def test_empty_relevant_set_is_skipped(self):
        cases = [
            evaluation.Case("nothing", "b.phase = 'nonexistent'")
        ]
        used, results = evaluation.evaluate(
            self.conn,
            cases=cases,
            modes={"keyword": {"use_keyword": True, "use_vector": False, "rerank": False}},
        )
        self.assertEqual(used, [])
        self.assertEqual(results["keyword"], [])

    def test_summary_averages(self):
        rows = [
            {"recall": 1.0, "precision": 0.5, "hit": 1.0, "mrr": 1.0},
            {"recall": 0.0, "precision": 0.0, "hit": 0.0, "mrr": 0.0},
        ]
        summary = evaluation.summarise(rows)
        self.assertEqual(summary["recall"], 0.5)
        self.assertEqual(summary["hit"], 0.5)


if __name__ == "__main__":
    unittest.main()
