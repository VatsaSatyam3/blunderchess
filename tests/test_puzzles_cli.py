"""End-to-end tests for `scripts/puzzles.py` (M5).

No engine: the puzzle is inserted directly, then the CLI is exercised.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from blunderchess.db import init_db  # noqa: E402

SCRIPT = ROOT / "scripts" / "puzzles.py"
FEN = "4k3/8/8/8/8/8/4P3/4K3 w - - 0 1"


def run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        timeout=60,
    )


class TestPuzzleCli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "test.db"
        conn = init_db(self.db)
        conn.execute(
            """
            INSERT INTO games (id, white, black, result, played_on, eco, pgn)
            VALUES ('g1', 'Me', 'Them', '1-0', '2026.01.01', 'C20', '1. e4 e5')
            """
        )
        conn.execute(
            """
            INSERT INTO puzzles
                (id, game_id, ply, fen, solution_uci, solution_san, line_uci,
                 gap_cp, mate_in, motif, phase)
            VALUES ('puzzleone', 'g1', 3, ?, 'e2e4', 'e4', 'e2e4 e8d8',
                    300, NULL, 'hanging piece', 'endgame')
            """,
            (FEN,),
        )
        conn.commit()
        conn.close()

    def tearDown(self):
        self.tmp.cleanup()

    def test_list_shows_the_puzzle(self):
        result = run("--db", str(self.db), "--list")
        self.assertEqual(result.returncode, 0)
        self.assertIn("puzzleone", result.stdout)
        self.assertIn("hanging piece", result.stdout)

    def test_list_on_empty_db_explains_the_builder(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty = Path(tmp) / "empty.db"
            result = run("--db", str(empty), "--list")
        self.assertEqual(result.returncode, 1)
        self.assertIn("build_puzzles.py", result.stdout)

    def test_show_prints_the_position(self):
        result = run("--db", str(self.db), "--show", "puzzle")
        self.assertEqual(result.returncode, 0)
        self.assertIn("White to move", result.stdout)
        self.assertIn(FEN, result.stdout)
        self.assertNotIn("solution:", result.stdout)

    def test_correct_move_passes(self):
        result = run("--db", str(self.db), "--solve", "puzzle", "--move", "e4")
        self.assertEqual(result.returncode, 0)
        self.assertIn("correct", result.stdout)
        self.assertIn("1. e4 Kd8", result.stdout)

    def test_uci_also_works(self):
        result = run("--db", str(self.db), "--solve", "puzzle", "--move", "e2e4")
        self.assertEqual(result.returncode, 0)

    def test_wrong_move_fails_without_revealing_it(self):
        result = run("--db", str(self.db), "--solve", "puzzle", "--move", "Kf1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("not the engine's move", result.stdout)
        self.assertNotIn("e4", result.stdout.replace("not the engine's move", ""))

    def test_unknown_id(self):
        result = run("--db", str(self.db), "--solve", "zzz", "--move", "e4")
        self.assertEqual(result.returncode, 1)
        self.assertIn("no puzzle starts with", result.stdout)

    def test_give_up_reveals_the_line(self):
        result = run("--db", str(self.db), "--give-up", "puzzle")
        self.assertEqual(result.returncode, 0)
        self.assertIn("solution: e4", result.stdout)
        self.assertIn("1. e4 Kd8", result.stdout)


if __name__ == "__main__":
    unittest.main()
