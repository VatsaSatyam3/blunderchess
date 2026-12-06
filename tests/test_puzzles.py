"""Puzzle-factory tests. The engine is faked; every gate is deterministic."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import chess  # noqa: E402

from blunderchess import engine, puzzles  # noqa: E402
from blunderchess.db import init_db  # noqa: E402
from blunderchess.ingest import position_key  # noqa: E402

SAMPLE = ROOT / "data" / "pgn" / "sample.pgn"
FEN = "4k3/8/8/8/8/8/4P3/4K3 w - - 0 1"


def line(uci: str, cp: int | None = 0, mate: int | None = None) -> engine.EvalLine:
    return engine.EvalLine(1, uci, cp, mate)


def analysis(lines, depth: int = 18, key: str = "") -> engine.Analysis:
    return engine.Analysis(key, depth, "fake", tuple(lines))


def candidate(fen: str = FEN, motifs=("hanging piece",)) -> puzzles.Candidate:
    return puzzles.Candidate(
        game_id="g1",
        ply=3,
        cost=400,
        kind="blunder",
        fen=fen,
        played_san="Kf1",
        best_uci="e2e4",
        phase="endgame",
        motifs=tuple(motifs),
    )


def fake_analyse(best, second, reply_best, reply_second):
    """Return an analyse() that answers multipv=3 then multipv=2."""

    def analyse(conn, fen, depth=18, multipv=3, handle=None):
        if multipv >= 3:
            return analysis([best, second], depth, fen)
        return analysis([reply_best, reply_second], depth, fen)

    return analyse


def adaptive_analyse():
    """A fake engine that always offers a legal move from whatever position."""

    def analyse(conn, fen, depth=18, multipv=3, handle=None):
        board = chess.Board(fen)
        moves = [move.uci() for move in board.legal_moves]
        best = moves[0] if moves else "0000"
        second = moves[1] if len(moves) > 1 else moves[0]
        if multipv >= 3:
            return analysis([line(best, 400), line(second, 100)], depth, fen)
        return analysis([line(best, 200), line(second, 50)], depth, fen)

    return analyse


def seed(conn) -> None:
    conn.execute(
        """
        INSERT INTO games (id, white, black, result, played_on, eco, pgn)
        VALUES ('g1', 'Sample White', 'Sample Black', '1-0', '2026.01.01', 'C70', ?)
        """,
        (SAMPLE.read_text(),),
    )
    rows = [
        (3, "blunder", 400, "Nf3", "g1f3", "d2d4", "opening"),
        (10, "mistake", 200, "Be7", "f8e7", "e8g8", "endgame"),
    ]
    for ply, kind, cost, san, uci, best, phase in rows:
        conn.execute(
            """
            INSERT INTO blunders (game_id, ply, kind, cost, san, uci, best_uci, phase)
            VALUES ('g1', ?, ?, ?, ?, ?, ?, ?)
            """,
            (ply, kind, cost, san, uci, best, phase),
        )
    conn.executemany(
        "INSERT INTO blunder_motifs (game_id, ply, motif) VALUES ('g1', ?, ?)",
        [(10, "allowed fork"), (10, "hanging piece")],
    )
    conn.commit()


class TestMotifPriority(unittest.TestCase):
    def test_puzzle_id_is_stable_and_short(self):
        first = puzzles.puzzle_id("8/8/8/8/8/8/4P3/4K3 w - -")
        second = puzzles.puzzle_id("8/8/8/8/8/8/4P3/4K3 w - -")
        self.assertEqual(first, second)
        self.assertEqual(len(first), 10)

    def test_most_specific_motif_wins(self):
        self.assertEqual(
            puzzles.primary_motif(("allowed fork", "hanging piece")),
            "hanging piece",
        )

    def test_mate_outranks_everything(self):
        self.assertEqual(
            puzzles.primary_motif(
                ("allowed fork", "missed capture", "allowed mate")
            ),
            "allowed mate",
        )

    def test_no_motifs(self):
        self.assertIsNone(puzzles.primary_motif(()))


class TestGap(unittest.TestCase):
    def test_gap_is_best_minus_second(self):
        self.assertEqual(
            puzzles.gap_between([line("e2e4", 400), line("e2e3", 100)]), 300
        )

    def test_mate_counts_as_a_large_score(self):
        gap = puzzles.gap_between([line("a1a2", None, 3), line("b1b2", 0)])
        self.assertEqual(gap, 9997)

    def test_single_line_counts_as_unique(self):
        self.assertGreater(
            puzzles.gap_between([line("e2e4", 20)]), puzzles.MIN_GAP_CP
        )

    def test_empty_lines(self):
        self.assertIsNone(puzzles.gap_between([]))


class TestForcedReply(unittest.TestCase):
    def test_engine_gap_makes_the_reply_forced(self):
        board = chess.Board(FEN)
        self.assertTrue(
            puzzles.reply_is_forced(
                board, analysis([line("e8d8", 200), line("e8f8", 50)])
            )
        )

    def test_two_equal_replies_are_not_forced(self):
        board = chess.Board(FEN)
        self.assertFalse(
            puzzles.reply_is_forced(
                board, analysis([line("e8d8", 200), line("e8f8", 150)])
            )
        )

    def test_game_over_is_forced(self):
        stalemate = chess.Board("7k/5Q2/6K1/8/8/8/8/8 b - - 0 1")
        self.assertTrue(stalemate.is_game_over())
        self.assertTrue(puzzles.reply_is_forced(stalemate, analysis([])))


class TestMakePuzzle(unittest.TestCase):
    def test_san_line_and_identity(self):
        board = chess.Board(FEN)
        result = puzzles.make_puzzle(
            candidate(),
            board,
            analysis([line("e2e4", 400), line("e2e3", 100)]),
            300,
        )
        self.assertEqual(result.id, puzzles.puzzle_id(position_key(board)))
        self.assertEqual(result.solution_san, "e4")
        self.assertEqual(result.line_uci, "e2e4")
        self.assertEqual(result.gap_cp, 300)
        self.assertEqual(result.motif, "hanging piece")


class TestAssess(unittest.TestCase):
    def test_kept_when_unique_and_not_lost(self):
        verdict = puzzles.assess(
            None,
            candidate(),
            analyse=fake_analyse(
                line("e2e4", 400), line("e2e3", 100),
                line("e8d8", 200), line("e8f8", 50),
            ),
        )
        self.assertEqual(verdict.status, "kept")
        self.assertIsNotNone(verdict.puzzle)
        self.assertEqual(verdict.gap_cp, 300)

    def test_rejects_a_position_already_lost(self):
        verdict = puzzles.assess(
            None,
            candidate(),
            analyse=fake_analyse(
                line("e2e4", -500), line("e2e3", -600),
                line("e8d8", 0), line("e8f8", 0),
            ),
        )
        self.assertEqual(verdict.status, "lost")
        self.assertIsNone(verdict.puzzle)

    def test_rejects_two_equally_good_moves(self):
        verdict = puzzles.assess(
            None,
            candidate(),
            analyse=fake_analyse(
                line("e2e4", 400), line("e2e3", 300),
                line("e8d8", 0), line("e8f8", 0),
            ),
        )
        self.assertEqual(verdict.status, "no_gap")

    def test_rejects_an_ambiguous_reply(self):
        verdict = puzzles.assess(
            None,
            candidate(),
            analyse=fake_analyse(
                line("e2e4", 400), line("e2e3", 100),
                line("e8d8", 200), line("e8f8", 150),
            ),
        )
        self.assertEqual(verdict.status, "ambiguous_reply")

    def test_rejects_an_illegal_engine_move(self):
        verdict = puzzles.assess(
            None,
            candidate(),
            analyse=fake_analyse(
                line("e7e5", 400), line("e2e3", 100),
                line("e8d8", 0), line("e8f8", 0),
            ),
        )
        self.assertEqual(verdict.status, "error")


class TestFactory(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = init_db(Path(self.tmp.name) / "test.db")
        seed(self.conn)
        self.analyse = adaptive_analyse()

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_candidates_are_ordered_by_cost(self):
        items = puzzles.load_candidates(self.conn)
        self.assertEqual([item.ply for item in items], [3, 10])

    def test_candidate_carries_motifs(self):
        items = {item.ply: item for item in puzzles.load_candidates(self.conn)}
        self.assertEqual(
            items[10].motifs, ("allowed fork", "hanging piece")
        )

    def test_build_writes_puzzles_and_attempts(self):
        stats = puzzles.build(self.conn, analyse=self.analyse)
        self.assertEqual(stats["candidates"], 2)
        self.assertEqual(stats["saved"], 2)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM puzzles").fetchone()[0], 2
        )
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM puzzle_attempts").fetchone()[0],
            2,
        )

    def test_second_build_is_a_no_op(self):
        puzzles.build(self.conn, analyse=self.analyse)
        again = puzzles.build(self.conn, analyse=self.analyse)
        self.assertEqual(again["candidates"], 0)

    def test_attempts_are_per_depth(self):
        puzzles.build(self.conn, depth=18, analyse=self.analyse)
        deeper = puzzles.build(self.conn, depth=19, analyse=self.analyse)
        self.assertEqual(deeper["candidates"], 2)

    def test_cached_score_is_read_without_the_engine(self):
        board = chess.Board(FEN)
        self.assertIsNone(puzzles.cached_score(self.conn, board))
        engine.ensure_position(self.conn, board)
        self.conn.execute(
            "INSERT OR REPLACE INTO eval_lines "
            "(position_key, depth, rank, uci, score_cp, mate_in, engine) "
            "VALUES (?, 12, 1, 'e2e4', -450, NULL, 'fake')",
            (position_key(board),),
        )
        self.conn.commit()
        self.assertEqual(puzzles.cached_score(self.conn, board), -450)

    def test_cached_lost_position_skips_engine_work(self):
        items = {item.ply: item for item in puzzles.load_candidates(self.conn)}
        target = items[3]
        board = chess.Board(target.fen)
        engine.ensure_position(self.conn, board)
        self.conn.execute(
            "INSERT OR REPLACE INTO eval_lines "
            "(position_key, depth, rank, uci, score_cp, mate_in, engine) "
            "VALUES (?, 12, 1, '0000', -900, NULL, 'fake')",
            (position_key(board),),
        )
        self.conn.commit()

        calls: list[str] = []
        inner = adaptive_analyse()

        def counting(conn, fen, **kwargs):
            calls.append(fen)
            return inner(conn, fen, **kwargs)

        stats = puzzles.build(self.conn, analyse=counting)
        self.assertEqual(stats["rejected"].get("lost"), 1)
        self.assertNotIn(target.fen, calls)
        self.assertEqual(len(calls), 2)  # the other candidate still gets two checks

    def test_transpositions_collapse_to_one_puzzle(self):
        duplicate = puzzles.Puzzle(
            id="shared",
            game_id="g1",
            ply=3,
            fen=FEN,
            solution_uci="e2e4",
            solution_san="e4",
            line_uci="e2e4",
            gap_cp=300,
            mate_in=None,
            motif=None,
            phase="endgame",
        )
        self.assertTrue(puzzles.save_puzzle(self.conn, duplicate))
        self.assertFalse(puzzles.save_puzzle(self.conn, duplicate))


if __name__ == "__main__":
    unittest.main()
