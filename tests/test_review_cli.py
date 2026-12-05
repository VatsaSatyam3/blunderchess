"""End-to-end tests for `scripts/review_game.py --pgn` (F5)."""

from __future__ import annotations

import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from blunderchess import engine  # noqa: E402

SCRIPT = ROOT / "scripts" / "review_game.py"
SAMPLE = ROOT / "data" / "pgn" / "sample.pgn"


def run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        timeout=300,
    )


class TestReviewCliErrors(unittest.TestCase):
    def test_missing_file_exits_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run(
                "--db", str(Path(tmp) / "t.db"),
                "--pgn", str(Path(tmp) / "nope.pgn"),
            )
        self.assertEqual(result.returncode, 1)
        self.assertIn("no such file", result.stdout)
        self.assertNotIn("Traceback", result.stderr)

    def test_malformed_pgn_stores_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bad = tmp_path / "bad.pgn"
            bad.write_text('[Event "bad"]\n\n1. e4 e5 2. Ke3 *\n')
            db = tmp_path / "t.db"
            result = run("--db", str(db), "--pgn", str(bad))

            self.assertEqual(result.returncode, 1)
            self.assertIn("no valid games", result.stdout)
            conn = sqlite3.connect(db)
            count = conn.execute("SELECT COUNT(*) FROM games").fetchone()[0]
            conn.close()
            self.assertEqual(count, 0)

    def test_game_number_out_of_range(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run(
                "--db", str(Path(tmp) / "t.db"),
                "--pgn", str(SAMPLE),
                "--game", "9",
            )
        self.assertEqual(result.returncode, 1)
        self.assertIn("--game must be 1..1", result.stdout)


@unittest.skipUnless(engine.find_engine(), "stockfish is not installed")
class TestReviewCliSuccess(unittest.TestCase):
    def test_reviews_a_pgn_file_without_prior_ingest(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run(
                "--db", str(Path(tmp) / "t.db"),
                "--pgn", str(SAMPLE),
                "--depth", "4",
                "--mine", "Sample White",
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Game   Sample White vs Sample Black", result.stdout)
        self.assertIn("Found ", result.stdout)


if __name__ == "__main__":
    unittest.main()
