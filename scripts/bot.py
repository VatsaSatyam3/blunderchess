#!/usr/bin/env python3
"""Play the player-replica bot (M7).

    python3 scripts/bot.py --player SpartanV333 --game <game_id>
    python3 scripts/bot.py --player SpartanV333 --fen "<fen>" --count 3

`--game` replays one of the player's real games and records every move the bot
would have made, including the blunders it would have reproduced.

`--play` runs the bot against Stockfish: the bot answers as the side to move,
the engine answers as the opponent, for `--count` bot moves.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import chess  # noqa: E402
from blunderchess import service  # noqa: E402
from blunderchess.bot import bot_move, build_player_bot  # noqa: E402
from blunderchess.db import DEFAULT_DB, connect  # noqa: E402


def best_move(fen: str) -> str:
    conn = connect(DEFAULT_DB)
    try:
        return service.best_move_uci(conn, fen)
    finally:
        conn.close()


def replay(player: str, game_id: str) -> dict:
    conn = connect(DEFAULT_DB)
    try:
        bot = service.get_player_bot(conn, player)
        return service.replay_player_bot(conn, bot, game_id, best_move)
    finally:
        conn.close()


def play(player: str, fen: str, count: int) -> list[dict]:
    conn = connect(DEFAULT_DB)
    try:
        bot = build_player_bot(conn, player)
        board = chess.Board(fen)
        played = []
        plies = 0
        while plies < max(2, count * 2) and not board.is_game_over():
            if plies % 2 == 0:
                move = bot_move(bot, board, best_move)
                san = board.san(move)
                board.push(move)
                played.append({"ply": plies + 1, "uci": move.uci(), "san": san})
            else:
                move = chess.Move.from_uci(best_move(board.fen()))
                san = board.san(move)
                board.push(move)
            plies += 1
        return played
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player", default="SpartanV333")
    parser.add_argument("--game")
    parser.add_argument("--fen")
    parser.add_argument("--count", type=int, default=3)
    args = parser.parse_args()

    if args.game:
        report = replay(args.player, args.game)
        print(
            f"player {args.player}: {report['moves_checked']} bot moves, "
            f"agreement {report['agreement']:.2f}, "
            f"blunders replayed {report['bot_blunders_replayed']}"
        )
        for move in report["moves"]:
            if not move["agreement"]:
                print(f"  deviation at ply {move['ply']}: bot played {move['bot_uci']}")
        return 0

    if args.fen:
        moves = play(args.player, args.fen, args.count)
        for move in moves:
            print(move)
        return 0

    parser.error("pass --game <id> or --fen <fen> with --count >= 1")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
