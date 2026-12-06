"""Unit tests for the M3 retrieval layer.

Embedding tests are opt-in because they download/load a model:

    BLUNDERCHESS_SLOW=1 ./.venv/bin/python -m unittest tests.test_search
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import numpy as np  # noqa: E402

from blunderchess import search  # noqa: E402
from blunderchess.db import init_db  # noqa: E402

SAMPLE = ROOT / "data" / "pgn" / "sample.pgn"

BLUNDERS = [
    (3, "inaccuracy", 60, "Nf3", "g1f3", "d2d4", "opening"),
    (10, "blunder", 350, "Be7", "f8e7", "e8g8", "endgame"),
]


def seed(conn, game_id: str = "g1") -> None:
    conn.execute(
        """
        INSERT INTO games (id, white, black, result, played_on, eco, pgn)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            game_id,
            "Sample White",
            "Sample Black",
            "1-0",
            "2026.01.01",
            "C70",
            SAMPLE.read_text(),
        ),
    )
    for ply, kind, cost, san, uci, best, phase in BLUNDERS:
        conn.execute(
            """
            INSERT INTO blunders (game_id, ply, kind, cost, san, uci, best_uci, phase)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (game_id, ply, kind, cost, san, uci, best, phase),
        )
    conn.execute(
        "INSERT INTO blunder_motifs (game_id, ply, motif) VALUES (?, 10, 'hanging piece')",
        (game_id,),
    )
    conn.commit()


class TestQueryTokens(unittest.TestCase):
    def test_strips_punctuation_and_lowercases(self):
        self.assertEqual(
            search.query_tokens("Queen-side, ATTACKS!"), ["queen", "side", "attacks"]
        )

    def test_drops_single_characters(self):
        self.assertEqual(search.query_tokens("a b endgame"), ["endgame"])

    def test_drops_stopwords_that_would_match_everything(self):
        self.assertEqual(
            search.query_tokens("where did I throw the game away"),
            ["throw", "away"],
        )


class TestFusion(unittest.TestCase):
    def test_document_in_both_rankings_wins(self):
        fused = search.fuse([["a", "b"], ["b", "c"]])
        self.assertEqual(fused[0][0], "b")

    def test_score_follows_reciprocal_rank(self):
        fused = dict(search.fuse([["a"], ["a"]], k=60))
        self.assertAlmostEqual(fused["a"], 2 / 61)

    def test_empty_rankings(self):
        self.assertEqual(search.fuse([]), [])


class TestVectorPacking(unittest.TestCase):
    def test_roundtrip(self):
        original = np.array([0.5, -1.25, 3.0], dtype=np.float32)
        restored = search.unpack(search.pack(original))
        self.assertEqual(restored.tolist(), original.tolist())


def make_hit(doc_id: str, text: str, score: float = 0.0) -> search.Hit:
    return search.Hit(
        doc_id=doc_id,
        score=score,
        text=text,
        fen="",
        kind="blunder",
        phase="endgame",
        cost=300,
        san="x",
        best_uci=None,
        game_id="g",
        ply=1,
        played_on="",
        white="",
        black="",
        result="",
    )


class TestRerank(unittest.TestCase):
    def test_scorer_reorders_without_losing_rrf_score(self):
        hits = [make_hit("a", "opening blunder"), make_hit("b", "endgame blunder")]

        def scorer(pairs):
            return [1.0 if "endgame" in text else 0.0 for _, text in pairs]

        ranked = search.rerank_hits("anything", hits, scorer=scorer)
        self.assertEqual([hit.doc_id for hit in ranked], ["b", "a"])
        self.assertEqual(ranked[0].rerank_score, 1.0)
        self.assertEqual(ranked[0].score, hits[1].score)

    def test_empty_input(self):
        self.assertEqual(search.rerank_hits("q", [], scorer=lambda pairs: []), [])


class TestBuildDocuments(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = init_db(Path(self.tmp.name) / "test.db")
        seed(self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_one_document_per_blunder(self):
        documents = search.build_documents(self.conn)
        self.assertEqual(len(documents), 2)
        self.assertEqual({d["doc_id"] for d in documents}, {"g1:003", "g1:010"})

    def test_text_carries_retrieval_metadata(self):
        documents = {d["doc_id"]: d for d in search.build_documents(self.conn)}
        first = documents["g1:003"]["text"]
        self.assertIn("inaccuracy", first)
        self.assertIn("Nf3", first)
        self.assertIn("opening", first)
        self.assertIn("0.60", first)

    def test_best_move_is_converted_to_san(self):
        documents = {d["doc_id"]: d for d in search.build_documents(self.conn)}
        self.assertIn("best was O-O", documents["g1:010"]["text"])

    def test_fen_is_the_position_before_the_move(self):
        documents = {d["doc_id"]: d for d in search.build_documents(self.conn)}
        # 5...Be7: before it, Black is to move.
        self.assertIn(" b ", documents["g1:010"]["fen"])

    def test_motifs_are_part_of_the_document(self):
        documents = {d["doc_id"]: d for d in search.build_documents(self.conn)}
        self.assertIn("motif hanging piece", documents["g1:010"]["text"])

    def test_a_move_without_motifs_adds_no_motif_filler(self):
        documents = {d["doc_id"]: d for d in search.build_documents(self.conn)}
        self.assertNotIn("motif", documents["g1:003"]["text"])


class TestEmbeddingFallback(unittest.TestCase):
    """A 512 MB host may not fit torch; search must still answer with BM25."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = init_db(Path(self.tmp.name) / "test.db")
        seed(self.conn)
        self.conn.execute(
            """
            INSERT INTO documents (doc_id, game_id, ply, text, fen)
            VALUES ('g1:010', 'g1', 10,
                    'blunder in the endgame, played Be7.', ?)
            """,
            ("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",),
        )
        self.conn.execute(
            "INSERT INTO documents_fts (doc_id, text) VALUES ('g1:010', ?)",
            ("blunder in the endgame, played Be7.",),
        )
        self.conn.execute(
            "INSERT INTO embeddings (doc_id, model, dim, vector) VALUES (?, ?, ?, ?)",
            (
                "g1:010",
                search.MODEL_NAME,
                search.EMBED_DIM,
                search.pack(np.zeros(search.EMBED_DIM, dtype=np.float32)),
            ),
        )
        self.conn.commit()

    def tearDown(self):
        search._embed_error = None
        self.conn.close()
        self.tmp.cleanup()

    def test_vector_failure_falls_back_to_keyword(self):
        from unittest import mock

        with mock.patch.object(search, "embed", side_effect=MemoryError("no room")):
            hits = search.search(self.conn, "endgame", k=2)
        self.assertEqual([hit.doc_id for hit in hits], ["g1:010"])
        self.assertIn("MemoryError", search.embedding_status())

    def test_off_never_loads_the_model(self):
        from unittest import mock

        with mock.patch.dict(os.environ, {"BLUNDERCHESS_EMBED": "off"}):
            with mock.patch.object(
                search, "embed", side_effect=AssertionError("model loaded")
            ):
                hits = search.search(self.conn, "endgame", k=2)
            self.assertEqual([hit.doc_id for hit in hits], ["g1:010"])
            self.assertEqual(
                search.embedding_status(), "disabled (BLUNDERCHESS_EMBED=off)"
            )

    def test_status_is_clear_when_the_vector_half_ran(self):
        from unittest import mock

        with mock.patch.object(
            search, "embed", return_value=np.zeros((1, search.EMBED_DIM))
        ):
            search.search(self.conn, "endgame", k=2)
        self.assertIsNone(search.embedding_status())


@unittest.skipUnless(
    os.environ.get("BLUNDERCHESS_SLOW") == "1",
    "set BLUNDERCHESS_SLOW=1 to run embedding tests",
)
class TestIndexAndSearch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = init_db(Path(self.tmp.name) / "test.db")
        seed(self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_index_writes_documents_and_vectors(self):
        stats = search.index_documents(self.conn)
        self.assertEqual(stats, {"documents": 2, "embedded": 2})
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0], 2
        )

    def test_reindex_embeds_nothing_new(self):
        search.index_documents(self.conn)
        again = search.index_documents(self.conn)
        self.assertEqual(again["embedded"], 0)

    def test_changed_text_invalidates_its_vector(self):
        search.index_documents(self.conn)
        self.conn.execute(
            "UPDATE documents SET text = 'tampered' WHERE doc_id = 'g1:003'"
        )
        self.conn.commit()
        again = search.index_documents(self.conn)
        self.assertEqual(again["embedded"], 1)

    def test_keyword_search_finds_the_endgame(self):
        search.index_documents(self.conn)
        hits = search.search(self.conn, "endgame", k=2, use_vector=False)
        self.assertTrue(hits)
        self.assertEqual(hits[0].doc_id, "g1:010")

    def test_vector_search_returns_matches(self):
        search.index_documents(self.conn)
        hits = search.search(self.conn, "late game collapse", k=2, use_keyword=False)
        self.assertTrue(hits)

    def test_hybrid_search_returns_ranked_hits(self):
        search.index_documents(self.conn)
        hits = search.search(self.conn, "blunder in the endgame", k=2)
        self.assertEqual(len(hits), 2)
        self.assertEqual(hits[0].doc_id, "g1:010")


if __name__ == "__main__":
    unittest.main()
