"""Unit tests for the Chess.com fetch layer (no network calls)."""

from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import fetch_chesscom as cc  # noqa: E402


class TestGamesToPgn(unittest.TestCase):
    def test_joins_two_games(self):
        games = [{"pgn": "1. e4 *"}, {"pgn": "1. d4 *"}]
        self.assertEqual(cc.games_to_pgn(games), "1. e4 *\n\n1. d4 *\n")

    def test_skips_games_without_pgn(self):
        games = [{"pgn": "1. e4 *"}, {"url": "x"}, {"pgn": ""}]
        self.assertEqual(cc.games_to_pgn(games), "1. e4 *\n")

    def test_empty_input(self):
        self.assertEqual(cc.games_to_pgn([]), "")


class TestMonthRange(unittest.TestCase):
    def test_single_month(self):
        self.assertEqual(cc.month_range(1, date(2026, 10, 15)), [(2026, 10)])

    def test_crosses_year_boundary(self):
        self.assertEqual(cc.month_range(3, date(2026, 1, 5)), [(2025, 11), (2025, 12), (2026, 1)])

    def test_is_oldest_first(self):
        months = cc.month_range(4, date(2026, 10, 1))
        self.assertEqual(months[0], (2026, 7))
        self.assertEqual(months[-1], (2026, 10))


if __name__ == "__main__":
    unittest.main()
