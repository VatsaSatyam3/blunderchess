"""Unit tests for the M0 position store and PGN ingestion."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import chess  # noqa: E402

from blunderchess import ingest  # noqa: E402
from blunderchess.db import init_db  # noqa: E402

SAMPLE = ROOT / "data" / "pgn" / "sample.pgn"


class TestPositionKey(unittest.TestCase):
    def test_drops_move_clocks(self):
        board = chess.Board()
        board.halfmove_clock = 9
        board.fullmove_number = 42
        self.assertEqual(
            ingest.position_key(board),
            "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -",
        )

    def test_transposition_shares_key(self):
        # 1. Nf3 d5 2. d4 and 1. d4 d5 2. Nf3 reach the same structure.
        a = chess.Board()
        for san in ("Nf3", "d5", "d4"):
            a.push_san(san)
        b = chess.Board()
        for san in ("d4", "d5", "Nf3"):
            b.push_san(san)
        self.assertEqual(ingest.position_key(a), ingest.position_key(b))


class TestPhase(unittest.TestCase):
    def test_start_is_opening(self):
        self.assertEqual(ingest.phase_for(chess.Board()), "opening")

    def test_late_with_many_pieces_is_middlegame(self):
        board = chess.Board()
        board.fullmove_number = 25
        self.assertEqual(ingest.phase_for(board), "middlegame")

    def test_few_pieces_is_endgame(self):
        board = chess.Board("8/8/8/4k3/8/4K3/8/8 w - - 0 1")
        self.assertEqual(ingest.phase_for(board), "endgame")


class TestIngest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = init_db(Path(self.tmp.name) / "test.db")

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_sample_ingests(self):
        stats = ingest.ingest_pgn(SAMPLE, self.conn)
        self.assertEqual(stats.games, 1)
        self.assertEqual(stats.plies, 10)

    def test_stats_records_the_ingested_id(self):
        stats = ingest.ingest_pgn(SAMPLE, self.conn)
        self.assertEqual(len(stats.ids), 1)
        stored = self.conn.execute("SELECT id FROM games").fetchone()[0]
        self.assertEqual(stats.ids, [stored])

    def test_reingest_still_reports_the_id(self):
        first = ingest.ingest_pgn(SAMPLE, self.conn)
        again = ingest.ingest_pgn(SAMPLE, self.conn)
        self.assertEqual(again.games, 0)
        self.assertEqual(again.ids, first.ids)

    def test_ply_numbering_and_sides(self):
        ingest.ingest_pgn(SAMPLE, self.conn)
        rows = self.conn.execute(
            "SELECT ply, move_no, side, san FROM plies ORDER BY ply"
        ).fetchall()
        self.assertEqual(rows[0]["ply"], 1)
        self.assertEqual(rows[0]["move_no"], 1)
        self.assertEqual(rows[0]["side"], "w")
        self.assertEqual(rows[0]["san"], "e4")
        self.assertEqual(rows[1]["side"], "b")
        self.assertEqual(rows[2]["move_no"], 2)

    def test_reingest_is_idempotent(self):
        ingest.ingest_pgn(SAMPLE, self.conn)
        again = ingest.ingest_pgn(SAMPLE, self.conn)
        self.assertEqual(again.games, 0)
        self.assertEqual(again.skipped, 1)
        count = self.conn.execute("SELECT COUNT(*) FROM games").fetchone()[0]
        self.assertEqual(count, 1)

    def test_positions_are_deduplicated(self):
        ingest.ingest_pgn(SAMPLE, self.conn)
        total = self.conn.execute("SELECT COUNT(*) FROM positions").fetchone()[0]
        self.assertEqual(total, 10)


if __name__ == "__main__":
    unittest.main()
