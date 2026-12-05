"""End-to-end tests for `scripts/batch_review.py`."""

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
from blunderchess.db import init_db  # noqa: E402
from blunderchess.ingest import ingest_pgn  # noqa: E402

SCRIPT = ROOT / "scripts" / "batch_review.py"
SAMPLE = ROOT / "data" / "pgn" / "sample.pgn"


def run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        timeout=300,
    )


@unittest.skipUnless(engine.find_engine(), "stockfish is not installed")
class TestBatchReview(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "batch.db"
        conn = init_db(self.db)
        ingest_pgn(SAMPLE, conn)
        conn.close()

    def tearDown(self):
        self.tmp.cleanup()

    def test_reviews_and_records_progress(self):
        result = run("--db", str(self.db), "--limit", "1", "--depth", "4")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("1 games reviewed", result.stdout)

        conn = sqlite3.connect(self.db)
        reviews = conn.execute("SELECT game_id, depth, side FROM reviews").fetchall()
        conn.close()
        self.assertEqual(len(reviews), 1)
        self.assertEqual(reviews[0][1], 4)
        self.assertEqual(reviews[0][2], "both")

    def test_second_run_skips_reviewed_games(self):
        run("--db", str(self.db), "--limit", "1", "--depth", "4")
        again = run("--db", str(self.db), "--limit", "1", "--depth", "4")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("0 games reviewed, 1 skipped", again.stdout)

    def test_redo_forces_a_second_pass(self):
        run("--db", str(self.db), "--limit", "1", "--depth", "4")
        again = run("--db", str(self.db), "--limit", "1", "--depth", "4", "--redo")
        self.assertIn("1 games reviewed", again.stdout)

    def test_mine_records_the_side(self):
        result = run(
            "--db", str(self.db), "--limit", "1", "--depth", "4",
            "--mine", "Sample White",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        conn = sqlite3.connect(self.db)
        side = conn.execute("SELECT side FROM reviews").fetchone()[0]
        conn.close()
        self.assertEqual(side, "w")

    def test_stranger_is_skipped(self):
        result = run(
            "--db", str(self.db), "--limit", "1", "--depth", "4",
            "--mine", "Nobody",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("0 games reviewed, 1 skipped", result.stdout)
        conn = sqlite3.connect(self.db)
        count = conn.execute("SELECT COUNT(*) FROM reviews").fetchone()[0]
        conn.close()
        self.assertEqual(count, 0)


if __name__ == "__main__":
    unittest.main()
