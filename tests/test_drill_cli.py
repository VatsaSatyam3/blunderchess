"""End-to-end tests for `scripts/drill.py`, driven through stdin."""

from __future__ import annotations

import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from blunderchess.db import init_db  # noqa: E402

SCRIPT = ROOT / "scripts" / "drill.py"
FEN = "4k3/8/8/8/8/8/4P3/4K3 w - - 0 1"


def run(db: Path, stdin: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--db", str(db), *args],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=60,
    )


class DrillCase(unittest.TestCase):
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
            VALUES ('p1', 'g1', 3, ?, 'e2e4', 'e4', 'e2e4 e8d8',
                    300, NULL, 'hanging piece', 'endgame')
            """,
            (FEN,),
        )
        conn.commit()
        conn.close()

    def tearDown(self):
        self.tmp.cleanup()

    def attempts(self) -> list[tuple[int, str | None]]:
        conn = sqlite3.connect(self.db)
        rows = conn.execute(
            "SELECT correct, move FROM drill_attempts ORDER BY id"
        ).fetchall()
        conn.close()
        return rows

    def test_typo_is_reprompted_without_recording(self):
        result = run(self.db, "Nf3\ne4\n", "--count", "1")
        self.assertEqual(result.returncode, 0)
        self.assertIn("try again", result.stdout)
        self.assertIn("correct", result.stdout)
        self.assertEqual(self.attempts(), [(1, "e2e4")])

    def test_wrong_legal_move_reveals_the_line_and_moves_on(self):
        result = run(self.db, "Kf1\n", "--count", "1")
        self.assertEqual(result.returncode, 0)
        self.assertIn("not the engine's move", result.stdout)
        self.assertIn("solution: e4", result.stdout)
        self.assertIn("1. e4 Kd8", result.stdout)
        self.assertEqual(self.attempts(), [(0, "e1f1")])

    def test_skip_records_an_incorrect_attempt(self):
        result = run(self.db, "skip\n", "--count", "1")
        self.assertEqual(result.returncode, 0)
        self.assertIn("solution: e4", result.stdout)
        self.assertEqual(self.attempts(), [(0, None)])

    def test_hint_never_reveals_the_move(self):
        result = run(self.db, "hint\nquit\n", "--count", "1")
        self.assertEqual(result.returncode, 0)
        self.assertIn("hint: hanging piece", result.stdout)
        self.assertNotIn("solution: e4", result.stdout)
        self.assertEqual(self.attempts(), [])

    def test_session_summary_reports_store_state(self):
        result = run(self.db, "e4\n", "--count", "1")
        self.assertIn("session: 1 shown, 1 solved", result.stdout)
        self.assertIn("store:   1/1 solved, 100% accuracy", result.stdout)

    def test_empty_store_explains_the_builder(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty = Path(tmp) / "empty.db"
            result = run(empty, "")
        self.assertEqual(result.returncode, 1)
        self.assertIn("build_puzzles.py", result.stdout)


if __name__ == "__main__":
    unittest.main()
