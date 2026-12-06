"""Web-app tests. No engine, no embedding model: pages and APIs only.

The app reads the same service layer as the CLIs, so these tests focus on HTTP
behaviour — status codes, solution leakage, recording, and rendering.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fastapi.testclient import TestClient  # noqa: E402

from blunderchess.db import init_db  # noqa: E402
from blunderchess.web import create_app  # noqa: E402

FEN = "4k3/8/8/8/8/8/4P3/4K3 w - - 0 1"
PUZZLE_ID = "p1test0001"


class WebCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = self.root / "test.db"
        self.eval_file = self.root / "eval.json"
        conn = init_db(self.db)
        conn.execute(
            """
            INSERT INTO games (id, white, black, result, played_on, eco, pgn)
            VALUES ('g1', 'Me', 'Them', '1-0', '2026.01.01', 'C20', '1. e4 e5')
            """
        )
        conn.execute(
            """
            INSERT INTO blunders
                (game_id, ply, kind, cost, san, uci, best_uci, phase)
            VALUES ('g1', 3, 'blunder', 500, 'Kf1', 'e1f1', 'e2e4', 'endgame')
            """
        )
        conn.execute(
            "INSERT INTO blunder_motifs (game_id, ply, motif) VALUES ('g1', 3, 'hanging piece')"
        )
        conn.execute(
            """
            INSERT INTO puzzles
                (id, game_id, ply, fen, solution_uci, solution_san, line_uci,
                 gap_cp, mate_in, motif, phase)
            VALUES (?, 'g1', 3, ?, 'e2e4', 'e4', 'e2e4 e8d8',
                    300, NULL, 'hanging piece', 'endgame')
            """,
            (PUZZLE_ID, FEN),
        )
        conn.execute(
            """
            INSERT INTO documents (doc_id, game_id, ply, text, fen)
            VALUES ('g1:3', 'g1', 3,
                    'blunder in the endgame, played Kf1, motif hanging piece.', ?)
            """,
            (FEN,),
        )
        conn.execute(
            "INSERT INTO documents_fts (doc_id, text) VALUES ('g1:3', ?)",
            ("blunder in the endgame, played Kf1, motif hanging piece.",),
        )
        conn.commit()
        conn.close()
        self.app = create_app(self.db, self.eval_file)

    def tearDown(self):
        self.tmp.cleanup()

    def client(self):
        return TestClient(self.app)

    def attempts(self):
        import sqlite3

        conn = sqlite3.connect(self.db)
        rows = conn.execute(
            "SELECT correct, move FROM drill_attempts ORDER BY id"
        ).fetchall()
        conn.close()
        return rows


class TestPages(WebCase):
    def test_dashboard_renders_every_section(self):
        with self.client() as client:
            response = client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Forge your way out of", response.text)
        self.assertIn("Your recurring weaknesses", response.text)
        self.assertIn("hanging piece", response.text)
        self.assertIn("Puzzles from your games", response.text)

    def test_drill_page_loads(self):
        with self.client() as client:
            response = client.get("/drill")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Drill the move you missed", response.text)
        self.assertIn("drill.js", response.text)

    def test_boards_are_server_rendered_with_64_squares(self):
        with self.client() as client:
            response = client.get("/puzzles")
        self.assertEqual(response.status_code, 200)
        self.assertGreaterEqual(response.text.count('class="sq '), 64)

    def test_search_page_renders_keyword_hit(self):
        with self.client() as client:
            response = client.get("/blunders?q=endgame&mode=keyword")
        self.assertEqual(response.status_code, 200)
        self.assertIn("hit-text", response.text)
        self.assertIn("endgame", response.text)

    def test_eval_page_without_metrics_tells_you_how_to_build_them(self):
        with self.client() as client:
            response = client.get("/eval")
        self.assertEqual(response.status_code, 200)
        self.assertIn("No saved evaluation yet", response.text)

    def test_eval_page_renders_saved_metrics(self):
        self.eval_file.write_text(
            json.dumps(
                {
                    "k": 10,
                    "cases": 24,
                    "total_cases": 24,
                    "generated_at": "2026-12-06T00:00:00+00:00",
                    "modes": {
                        "keyword": {
                            "summary": {
                                "recall": 0.4,
                                "precision": 0.6,
                                "mrr": 0.8,
                                "hit": 0.9,
                            },
                            "small_recall": 0.7,
                            "small_cases": 5,
                        }
                    },
                }
            )
        )
        with self.client() as client:
            response = client.get("/eval")
        self.assertEqual(response.status_code, 200)
        self.assertIn("0.800", response.text)
        self.assertIn("0.900", response.text)

    def test_unknown_page_uses_the_error_template(self):
        with self.client() as client:
            response = client.get("/nope")
        self.assertEqual(response.status_code, 404)
        self.assertIn("Back to drilling", response.text)


class TestConnectionThreading(unittest.TestCase):
    def test_connection_may_close_on_another_thread(self):
        # Regression: FastAPI entered and exited the dependency on different
        # threadpool threads, and uvicorn surfaced the close error only in the
        # server log. `check_same_thread=False` is what makes this legal.
        import threading

        from blunderchess.db import connect

        with tempfile.TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / "thread.db")
            finished = threading.Event()

            def closer():
                conn.close()
                finished.set()

            worker = threading.Thread(target=closer)
            worker.start()
            worker.join(timeout=5)
            self.assertTrue(finished.is_set())


class TestPuzzleApi(WebCase):
    def test_next_puzzle_has_a_board_but_no_solution(self):
        with self.client() as client:
            data = client.get("/api/puzzles/next").json()
        self.assertEqual(data["id"], PUZZLE_ID)
        self.assertEqual(len(data["board"]["squares"]), 64)
        self.assertNotIn("solution", data)
        self.assertNotIn("line_uci", data)

    def test_hint_reveals_motif_only(self):
        with self.client() as client:
            data = client.get(f"/api/puzzles/{PUZZLE_ID}/hint").json()
        self.assertEqual(data["motif"], "hanging piece")
        self.assertNotIn("solution", data)

    def test_correct_move_returns_line_and_after_board(self):
        with self.client() as client:
            data = client.post(
                f"/api/puzzles/{PUZZLE_ID}/check", json={"move": "e4"}
            ).json()
        self.assertTrue(data["correct"])
        self.assertEqual(data["line_san"], "1. e4 Kd8")
        self.assertIn("board_after", data)
        self.assertEqual(self.attempts(), [(1, "e2e4")])

    def test_wrong_legal_move_reveals_and_records(self):
        with self.client() as client:
            data = client.post(
                f"/api/puzzles/{PUZZLE_ID}/check", json={"move": "Kf1"}
            ).json()
        self.assertFalse(data["correct"])
        self.assertEqual(data["solution"], "e4")
        self.assertIn("line_san", data)
        self.assertEqual(self.attempts(), [(0, "e1f1")])

    def test_illegal_move_is_a_400_and_does_not_record(self):
        with self.client() as client:
            response = client.post(
                f"/api/puzzles/{PUZZLE_ID}/check", json={"move": "Qh8"}
            )
        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json())
        self.assertEqual(self.attempts(), [])

    def test_give_up_records_and_reveals(self):
        with self.client() as client:
            data = client.post(
                f"/api/puzzles/{PUZZLE_ID}/give-up"
            ).json()
        self.assertEqual(data["solution"], "e4")
        self.assertIn("board_after", data)
        self.assertEqual(self.attempts(), [(0, None)])

    def test_progress_is_shared_with_the_cli(self):
        with self.client() as client:
            client.post(
                f"/api/puzzles/{PUZZLE_ID}/check", json={"move": "e4"}
            )
            data = client.get("/api/progress").json()
        self.assertEqual(data["attempts"], 1)
        self.assertEqual(data["solved"], 1)
        self.assertEqual(data["remaining"], 0)

    def test_unknown_puzzle_is_json_404(self):
        with self.client() as client:
            response = client.get("/api/puzzles/zzz")
        self.assertEqual(response.status_code, 404)
        self.assertIn("no puzzle starts with", response.json()["error"])

    def test_health_reports_the_database(self):
        with self.client() as client:
            data = client.get("/healthz").json()
        self.assertEqual(data["status"], "ok")
        self.assertTrue(data["db"].endswith("test.db"))


class TestSearchApi(WebCase):
    def test_keyword_search_returns_a_plain_list(self):
        with self.client() as client:
            data = client.get("/api/search?q=endgame&mode=keyword").json()
        self.assertIsInstance(data, list)
        self.assertEqual(data[0]["doc_id"], "g1:3")

    def test_blank_query_is_rejected(self):
        with self.client() as client:
            response = client.get("/api/search?q=%20&mode=keyword")
        self.assertEqual(response.status_code, 400)

    def test_bad_mode_falls_back_to_hybrid(self):
        # The page coerces unknown modes instead of failing a link.
        with self.client() as client:
            response = client.get("/blunders?q=endgame&mode=magic")
        self.assertEqual(response.status_code, 200)


if __name__ == "__main__":
    unittest.main()
