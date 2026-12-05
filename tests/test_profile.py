"""Player-model tests: aggregation, ordering, capping, side filter."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from blunderchess import profile  # noqa: E402
from blunderchess.db import init_db  # noqa: E402


def seed(conn) -> None:
    conn.execute(
        """
        INSERT INTO games (id, white, black, result, played_on, eco, pgn)
        VALUES ('g1', 'Me', 'Them', '1-0', '2026.01.01', 'C20', '1. e4 e5')
        """
    )
    rows = [
        (1, "blunder", 400, "opening"),
        (2, "blunder", 99999, "middlegame"),  # mate swing, must be capped
        (3, "inaccuracy", 100, "endgame"),
    ]
    for ply, kind, cost, phase in rows:
        conn.execute(
            """
            INSERT INTO blunders (game_id, ply, kind, cost, san, uci, best_uci, phase)
            VALUES ('g1', ?, ?, ?, 'x', 'a1a2', NULL, ?)
            """,
            (ply, kind, cost, phase),
        )
    conn.executemany(
        "INSERT INTO blunder_motifs (game_id, ply, motif) VALUES ('g1', ?, ?)",
        [(1, "hanging piece"), (1, "allowed fork"), (3, "hanging piece")],
    )
    conn.commit()


class TestBuckets(unittest.TestCase):
    def test_bucket_average_is_cost_per_move(self):
        bucket = profile._bucket("x", [{"cost": 300}, {"cost": 500}], 1000)
        self.assertEqual(bucket.count, 2)
        self.assertEqual(bucket.cost, 800)
        self.assertEqual(bucket.average, 400.0)

    def test_cap_limits_one_catastrophe(self):
        bucket = profile._bucket("x", [{"cost": 99999}], 1000)
        self.assertEqual(bucket.cost, 1000)

    def test_empty_group_is_zero_not_a_crash(self):
        bucket = profile._bucket("x", [], 1000)
        self.assertEqual(bucket.average, 0.0)


class TestLoadBlunders(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = init_db(Path(self.tmp.name) / "test.db")
        seed(self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_motifs_follow_the_move(self):
        items = {item["ply"]: item for item in profile.load_blunders(self.conn)}
        self.assertEqual(items[1]["motifs"], ["hanging piece", "allowed fork"])
        self.assertEqual(items[2]["motifs"], [])

    def test_side_comes_from_ply_parity(self):
        items = {item["ply"]: item for item in profile.load_blunders(self.conn)}
        self.assertEqual(items[1]["side"], "white")
        self.assertEqual(items[2]["side"], "black")

    def test_user_filter_keeps_only_that_players_moves(self):
        items = profile.load_blunders(self.conn, user="me")
        self.assertEqual([item["ply"] for item in items], [1, 3])

    def test_user_filter_is_case_insensitive(self):
        items = profile.load_blunders(self.conn, user="THEM")
        self.assertEqual([item["ply"] for item in items], [2])

    def test_unknown_user_yields_nothing(self):
        self.assertEqual(profile.load_blunders(self.conn, user="nobody"), [])


class TestBuildProfile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = init_db(Path(self.tmp.name) / "test.db")
        seed(self.conn)
        self.profile = profile.build_profile(self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_counts(self):
        self.assertEqual(self.profile.total, 3)
        self.assertEqual(self.profile.kinds, {"blunder": 2, "inaccuracy": 1})

    def test_cost_is_capped_overall(self):
        self.assertEqual(self.profile.capped_cost, 1500)

    def test_motifs_merge_across_moves_and_rank_by_cost(self):
        top = self.profile.by_motif[0]
        self.assertEqual(top.label, "hanging piece")
        self.assertEqual(top.count, 2)
        self.assertEqual(top.cost, 500)
        self.assertEqual([bucket.label for bucket in self.profile.by_motif],
                         ["hanging piece", "allowed fork"])

    def test_capped_mate_swing_leads_the_phase_table(self):
        self.assertEqual(self.profile.by_phase[0].label, "middlegame")
        self.assertEqual(self.profile.by_phase[0].cost, 1000)

    def test_side_table_ranks_the_worse_colour(self):
        self.assertEqual(
            [(bucket.label, bucket.cost) for bucket in self.profile.by_side],
            [("black", 1000), ("white", 500)],
        )

    def test_weaknesses_returns_the_headline_motifs(self):
        self.assertEqual(
            [bucket.label for bucket in self.profile.weaknesses(1)],
            ["hanging piece"],
        )

    def test_profile_for_one_player(self):
        profile_me = profile.build_profile(self.conn, user="me")
        self.assertEqual(profile_me.total, 2)
        self.assertEqual(profile_me.capped_cost, 500)


if __name__ == "__main__":
    unittest.main()
