"""Motif tests. Boards are hand-built so each assertion has a known answer."""

from __future__ import annotations

import sys
import io
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import chess  # noqa: E402

from blunderchess import motifs  # noqa: E402


def board(fen: str) -> chess.Board:
    return chess.Board(fen)


class TestSee(unittest.TestCase):
    def test_free_knight_is_worth_three(self):
        position = board("4k3/8/8/3n4/4P3/8/8/4K3 w - - 0 1")
        self.assertEqual(motifs._see(position, chess.D5, chess.WHITE), 3)

    def test_knight_defended_by_a_pawn_is_worth_two(self):
        position = board("4k3/8/2p5/3n4/4P3/8/8/4K3 w - - 0 1")
        self.assertEqual(motifs._see(position, chess.D5, chess.WHITE), 2)

    def test_no_attackers_is_zero(self):
        position = board("4k3/8/8/8/8/8/8/4K3 w - - 0 1")
        self.assertEqual(motifs._see(position, chess.D5, chess.WHITE), 0)


class TestCaptureWins(unittest.TestCase):
    def test_undefended_knight(self):
        position = board("4k3/8/8/3n4/4P3/8/8/4K3 w - - 0 1")
        self.assertTrue(motifs.capture_wins(position, min_victim=3))

    def test_defended_knight_still_profitable_for_a_pawn(self):
        position = board("4k3/8/2p5/3n4/4P3/8/8/4K3 w - - 0 1")
        self.assertTrue(motifs.capture_wins(position, min_victim=3))

    def test_free_pawn_counts_at_one_but_not_three(self):
        position = board("4k3/8/8/3p4/4P3/8/8/4K3 w - - 0 1")
        self.assertTrue(motifs.capture_wins(position, min_victim=1))
        self.assertFalse(motifs.capture_wins(position, min_victim=3))

    def test_no_captures_at_all(self):
        position = board("4k3/8/8/8/8/8/8/4K3 w - - 0 1")
        self.assertFalse(motifs.capture_wins(position))

    def test_pinned_defender_does_not_save_the_piece(self):
        # The c6 pawn defends the d5 bishop, but recapturing would expose the
        # king on c8 to the rook on c1, so the bishop is genuinely lost.
        position = board("2k5/8/2p5/3b4/4P3/8/8/2R1K3 w - - 0 1")
        self.assertEqual(motifs._see(position, chess.D5, chess.WHITE), 3)
        self.assertTrue(motifs.capture_wins(position, min_victim=3))


class TestFork(unittest.TestCase):
    def test_knight_forking_king_and_rook(self):
        position = board("r3k3/8/8/1N6/8/8/8/4K3 w - - 0 1")
        self.assertTrue(motifs.fork_available(position))

    def test_bare_kings_offer_no_fork(self):
        position = board("4k3/8/8/8/8/8/8/4K3 w - - 0 1")
        self.assertFalse(motifs.fork_available(position))


class TestDetectMotifs(unittest.TestCase):
    def test_hanging_piece(self):
        # White walks the king away and leaves the d4 knight to the rook.
        before = board("3rk3/8/8/8/3N4/8/8/4K3 w - - 0 1")
        found = motifs.detect_motifs(before, chess.Move.from_uci("e1f1"), 350)
        self.assertIn("hanging piece", found)

    def test_allowed_mate_from_cost(self):
        before = board("4k3/8/8/8/8/8/8/4K3 w - - 0 1")
        found = motifs.detect_motifs(before, chess.Move.from_uci("e1f1"), 9999)
        self.assertEqual(found, ["allowed mate"])

    def test_missed_capture_uses_the_engine_best_move(self):
        before = board("4k3/8/8/3p4/4P3/8/8/4K3 w - - 0 1")
        found = motifs.detect_motifs(
            before, chess.Move.from_uci("e1f1"), 300, best_uci="e4d5"
        )
        self.assertIn("missed capture", found)

    def test_playing_the_best_capture_is_not_a_missed_capture(self):
        before = board("4k3/8/8/3p4/4P3/8/8/4K3 w - - 0 1")
        found = motifs.detect_motifs(
            before, chess.Move.from_uci("e4d5"), 300, best_uci="e4d5"
        )
        self.assertNotIn("missed capture", found)

    def test_bad_best_uci_is_ignored(self):
        before = board("4k3/8/8/8/8/8/8/4K3 w - - 0 1")
        found = motifs.detect_motifs(before, chess.Move.from_uci("e1f1"), 300, "nonsense")
        self.assertEqual(found, [])

    def test_motifs_are_sorted_and_unique(self):
        before = board("3rk3/8/8/8/3N4/8/8/4K3 w - - 0 1")
        found = motifs.detect_motifs(before, chess.Move.from_uci("e1f1"), 9999)
        self.assertEqual(found, sorted(set(found)))


class TestReplay(unittest.TestCase):
    def test_sample_pgn_produces_one_board_per_ply_plus_start(self):
        pgn = (ROOT / "data" / "pgn" / "sample.pgn").read_text()
        boards = motifs.replay(pgn)
        game = chess.pgn.read_game(io.StringIO(pgn))
        self.assertEqual(len(boards), game.end().ply() + 1)

    def test_unparseable_pgn_yields_only_the_starting_board(self):
        boards = motifs.replay("not a pgn")
        self.assertEqual(len(boards), 1)
        self.assertEqual(boards[0].fen(), chess.Board().fen())


if __name__ == "__main__":
    unittest.main()
