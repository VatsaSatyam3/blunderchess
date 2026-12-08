"""Deterministic tools shared by the MCP server, the drill CLI and scripts.

Nothing here is a model call. Every answer comes from Stockfish, SQLite or the
engine-checked puzzle store, which is what keeps an agent honest: it can ask for
facts and assemble an explanation, but it cannot invent a move.

Functions take an open SQLite connection and return plain dictionaries so they
serialize directly into MCP content, JSON or a terminal.
"""

from __future__ import annotations

import sqlite3
from dataclasses import asdict

import chess
import chess.engine

from blunderchess import engine, profile
from blunderchess import puzzles as puzzle_mod
from blunderchess import search as search_mod
from blunderchess.blunders import to_cp
from blunderchess.bot import (
    PlayerBot,
    bot_move,
    build_player_bot,
    explain_move,
    replay_player_bot,
)
from blunderchess.chessview import san_line, side_to_move

MAX_K = 50
MIN_DEPTH, MAX_DEPTH = 8, 22
MIN_MULTIPV, MAX_MULTIPV = 1, 5

PUZZLE_COLUMNS = (
    "p.id, p.game_id, p.ply, p.fen, p.solution_uci, p.solution_san, "
    "p.line_uci, p.gap_cp, p.mate_in, p.motif, p.phase, "
    "g.white, g.black, g.played_on, g.result"
)


def _clamp(value: int, low: int, high: int, name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{name} must be an integer")
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}")
    return value


def _board(fen: str) -> chess.Board:
    if not isinstance(fen, str) or not fen.strip():
        raise ValueError("fen is required")
    try:
        return chess.Board(fen)
    except ValueError as exc:
        raise ValueError(f"invalid FEN: {fen}") from exc


# --------------------------------------------------------------------------- #
# engine
# --------------------------------------------------------------------------- #

def analyze_position(
    conn: sqlite3.Connection,
    fen: str,
    depth: int = 16,
    multipv: int = 3,
) -> dict:
    """Stockfish's top lines for a position, with SAN and a display score."""
    board = _board(fen)
    depth = _clamp(depth, MIN_DEPTH, MAX_DEPTH, "depth")
    multipv = _clamp(multipv, MIN_MULTIPV, MAX_MULTIPV, "multipv")

    analysis = engine.analyse(
        conn, board.fen(), depth=depth, multipv=multipv
    )
    lines = []
    for line in analysis.lines:
        move = chess.Move.from_uci(line.uci)
        legal = move in board.legal_moves
        lines.append(
            {
                "rank": line.rank,
                "uci": line.uci,
                "san": board.san(move) if legal else line.uci,
                "score": engine.format_score(line),
                "score_cp": to_cp(line),
                "mate_in": line.mate_in,
            }
        )
    return {
        "fen": board.fen(),
        "side_to_move": side_to_move(board.fen()),
        "depth": analysis.depth,
        "engine": analysis.engine,
        "lines": lines,
    }


# --------------------------------------------------------------------------- #
# retrieval and profile
# --------------------------------------------------------------------------- #

def search_blunders(
    conn: sqlite3.Connection,
    query: str,
    k: int = 5,
    mode: str = "hybrid",
) -> list[dict]:
    """Hybrid, keyword-only or vector-only search over the stored mistakes."""
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query is required")
    k = _clamp(k, 1, MAX_K, "k")
    if mode not in {"hybrid", "keyword", "vector"}:
        raise ValueError("mode must be hybrid, keyword or vector")

    hits = search_mod.search(
        conn,
        query,
        k=k,
        use_keyword=mode in {"hybrid", "keyword"},
        use_vector=mode in {"hybrid", "vector"},
    )
    return [
        {
            "doc_id": hit.doc_id,
            "score": hit.score,
            "text": hit.text,
            "fen": hit.fen,
            "kind": hit.kind,
            "phase": hit.phase,
            "cost": hit.cost,
            "san": hit.san,
            "best_uci": hit.best_uci,
            "game_id": hit.game_id,
            "ply": hit.ply,
            "played_on": hit.played_on,
            "white": hit.white,
            "black": hit.black,
            "result": hit.result,
        }
        for hit in hits
    ]


def get_weaknesses(
    conn: sqlite3.Connection,
    user: str | None = None,
    top: int = 5,
) -> dict:
    """Cost-weighted profile: motifs, phases, openings, colours."""
    top = _clamp(top, 1, 50, "top")
    prof = profile.build_profile(conn, user=user)
    return {
        "total": prof.total,
        "kinds": prof.kinds,
        "capped_cost": prof.capped_cost,
        "headline": [asdict(bucket) for bucket in prof.weaknesses(top)],
        "motifs": [asdict(bucket) for bucket in prof.by_motif],
        "phases": [asdict(bucket) for bucket in prof.by_phase],
        "openings": [asdict(bucket) for bucket in prof.by_opening],
        "sides": [asdict(bucket) for bucket in prof.by_side],
    }


# --------------------------------------------------------------------------- #
# puzzles
# --------------------------------------------------------------------------- #

def _puzzle_row(conn: sqlite3.Connection, puzzle_id: str):
    puzzle_id = (puzzle_id or "").strip()
    if not puzzle_id:
        raise ValueError("puzzle_id is required")
    rows = conn.execute(
        f"SELECT {PUZZLE_COLUMNS} FROM puzzles p "
        "JOIN games g ON g.id = p.game_id WHERE p.id LIKE ?",
        (puzzle_id + "%",),
    ).fetchall()
    if not rows:
        raise LookupError(f"no puzzle starts with {puzzle_id!r}")
    if len(rows) > 1:
        options = ", ".join(row["id"] for row in rows[:6])
        raise ValueError(f"{len(rows)} puzzles match; be more specific: {options}")
    return rows[0]


def _puzzle_meta(row) -> dict:
    return {
        "id": row["id"],
        "game_id": row["game_id"],
        "ply": row["ply"],
        "fen": row["fen"],
        "side_to_move": side_to_move(row["fen"]),
        "phase": row["phase"],
        "motif": row["motif"],
        "gap_cp": row["gap_cp"],
        "mate_in": row["mate_in"],
        "game": {
            "white": row["white"],
            "black": row["black"],
            "played_on": row["played_on"],
            "result": row["result"],
        },
    }


def next_puzzle(
    conn: sqlite3.Connection,
    motif: str | None = None,
    phase: str | None = None,
    hint: bool = False,
    exclude: list[str] | None = None,
) -> dict:
    """Pick a puzzle, preferring ones you have not solved yet.

    The solution is never part of the response. `hint` exposes the motif, not
    the move.
    """
    if phase is not None and phase not in {"opening", "middlegame", "endgame"}:
        raise ValueError("phase must be opening, middlegame or endgame")
    if conn.execute("SELECT 1 FROM puzzles LIMIT 1").fetchone() is None:
        raise LookupError("no puzzles in the store; run scripts/build_puzzles.py")

    exclude = [item for item in (exclude or []) if item]
    clauses, params = [], []
    if motif:
        clauses.append("p.motif = ?")
        params.append(motif)
    if phase:
        clauses.append("p.phase = ?")
        params.append(phase)

    def pick(only_unsolved: bool, ignore_exclude: bool) -> dict | None:
        where = list(clauses)
        local = list(params)
        if only_unsolved:
            where.append("solved.puzzle_id IS NULL")
        if exclude and not ignore_exclude:
            placeholders = ", ".join("?" for _ in exclude)
            where.append(f"p.id NOT IN ({placeholders})")
            local.extend(exclude)
        sql = (
            f"SELECT {PUZZLE_COLUMNS}, "
            "CASE WHEN solved.puzzle_id IS NULL THEN 0 ELSE 1 END AS seen "
            "FROM puzzles p JOIN games g ON g.id = p.game_id "
            "LEFT JOIN (SELECT DISTINCT puzzle_id FROM drill_attempts "
            "           WHERE correct = 1) solved ON solved.puzzle_id = p.id "
        )
        if where:
            sql += "WHERE " + " AND ".join(where) + " "
        sql += "ORDER BY RANDOM() LIMIT 1"
        return conn.execute(sql, local).fetchone()

    # Preference order: unseen, then seen, then (only if `exclude` starved the
    # pool) unseen ignoring exclusions. Motif/phase filters are never ignored.
    row = (
        pick(only_unsolved=True, ignore_exclude=False)
        or pick(only_unsolved=False, ignore_exclude=False)
        or pick(only_unsolved=True, ignore_exclude=True)
        or pick(only_unsolved=False, ignore_exclude=True)
    )
    if row is None:
        raise LookupError("no puzzle matches those filters")

    result = _puzzle_meta(row)
    result["seen"] = bool(row["seen"])
    result["hint"] = row["motif"] if hint else None
    return result


def get_puzzle(
    conn: sqlite3.Connection, puzzle_id: str, reveal: bool = False
) -> dict:
    """One puzzle by id prefix. The solution is opt-in."""
    row = _puzzle_row(conn, puzzle_id)
    result = _puzzle_meta(row)
    if reveal:
        result["solution"] = row["solution_san"]
        result["solution_uci"] = row["solution_uci"]
        result["line_uci"] = row["line_uci"]
        result["line_san"] = san_line(row["fen"], row["line_uci"])
    return result


def list_puzzles(
    conn: sqlite3.Connection,
    motif: str | None = None,
    phase: str | None = None,
    limit: int = 20,
) -> list[dict]:
    """Catalogue without solutions, so a drill cannot be spoiled."""
    limit = _clamp(limit, 1, MAX_K, "limit")
    if phase is not None and phase not in {"opening", "middlegame", "endgame"}:
        raise ValueError("phase must be opening, middlegame or endgame")

    clauses, params = [], []
    if motif:
        clauses.append("p.motif = ?")
        params.append(motif)
    if phase:
        clauses.append("p.phase = ?")
        params.append(phase)
    where = f"WHERE {' AND '.join(clauses)} " if clauses else ""
    rows = conn.execute(
        f"SELECT {PUZZLE_COLUMNS} FROM puzzles p JOIN games g ON g.id = p.game_id "
        f"{where}ORDER BY p.gap_cp DESC LIMIT ?",
        (*params, limit),
    ).fetchall()
    return [_puzzle_meta(row) for row in rows]


def check_move(
    conn: sqlite3.Connection,
    puzzle_id: str,
    move: str,
    reveal: bool = False,
    record: bool = True,
) -> dict:
    """Verify a move against the stored Stockfish solution."""
    if not isinstance(move, str) or not move.strip():
        raise ValueError("move is required (SAN or UCI)")
    row = _puzzle_row(conn, puzzle_id)
    board = chess.Board(row["fen"])

    try:
        parsed = board.parse_san(move)
    except ValueError:
        try:
            parsed = chess.Move.from_uci(move)
        except ValueError as exc:
            raise ValueError(f"{move!r} is not a move") from exc
    if parsed not in board.legal_moves:
        raise ValueError(f"{move!r} is not legal in this position")

    correct = parsed.uci() == row["solution_uci"]
    if record:
        conn.execute(
            "INSERT INTO drill_attempts (puzzle_id, correct, move) VALUES (?, ?, ?)",
            (row["id"], int(correct), parsed.uci()),
        )
        conn.commit()

    after_fen = row["fen"]
    try:
        solution = chess.Move.from_uci(row["solution_uci"])
    except ValueError:
        solution = None
    if solution is not None and solution in board.legal_moves:
        after = board.copy(stack=False)
        after.push(solution)
        after_fen = after.fen()

    result = {
        "puzzle_id": row["id"],
        "fen": row["fen"],
        "after_fen": after_fen,
        "correct": correct,
        "played": board.san(parsed),
    }
    if correct or reveal:
        result["solution"] = row["solution_san"]
        result["line_uci"] = row["line_uci"]
        result["line_san"] = san_line(row["fen"], row["line_uci"])
    else:
        result["message"] = "not the engine's move"
    return result


def give_up(conn: sqlite3.Connection, puzzle_id: str) -> dict:
    """Reveal a puzzle and record an incorrect attempt (a skip is not free)."""
    row = _puzzle_row(conn, puzzle_id)
    conn.execute(
        "INSERT INTO drill_attempts (puzzle_id, correct, move) VALUES (?, 0, NULL)",
        (row["id"],),
    )
    conn.commit()
    result = _puzzle_meta(row)
    result["solution"] = row["solution_san"]
    result["solution_uci"] = row["solution_uci"]
    result["line_uci"] = row["line_uci"]
    result["line_san"] = san_line(row["fen"], row["line_uci"])
    try:
        solution = chess.Move.from_uci(row["solution_uci"])
    except ValueError:
        solution = None
    board = chess.Board(row["fen"])
    if solution is not None and solution in board.legal_moves:
        board.push(solution)
        result["after_fen"] = board.fen()
    return result


def get_progress(conn: sqlite3.Connection) -> dict:
    """Drill accuracy and coverage, straight from the attempts table."""
    total = conn.execute("SELECT COUNT(*) FROM puzzles").fetchone()[0]
    attempts = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(correct), 0) AS c FROM drill_attempts"
    ).fetchone()
    solved = conn.execute(
        "SELECT COUNT(DISTINCT puzzle_id) FROM drill_attempts WHERE correct = 1"
    ).fetchone()[0]
    return {
        "puzzles": total,
        "attempts": attempts["n"],
        "correct": attempts["c"],
        "accuracy": attempts["c"] / attempts["n"] if attempts["n"] else 0.0,
        "solved": solved,
        "remaining": max(0, total - solved),
    }


def get_stats(conn: sqlite3.Connection) -> dict:
    """Corpus and drill totals for the dashboard."""
    counts = {}
    for table in ("games", "plies", "positions", "blunders", "documents", "puzzles"):
        counts[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    kinds = {
        row["kind"]: row["n"]
        for row in conn.execute(
            "SELECT kind, COUNT(*) AS n FROM blunders GROUP BY kind"
        )
    }
    return {"counts": counts, "kinds": kinds, "drill": get_progress(conn)}


def recent_blunders(conn: sqlite3.Connection, limit: int = 6) -> list[dict]:
    """Newest flagged moves with the position *before* the move."""
    limit = _clamp(limit, 1, MAX_K, "limit")
    rows = conn.execute(
        """
        SELECT b.game_id, b.ply, b.kind, b.cost, b.san, b.best_uci, b.phase,
               g.white, g.black, g.played_on, g.result,
               COALESCE(prev_pos.fen, ?) AS fen,
               (SELECT group_concat(m.motif, ', ')
                  FROM blunder_motifs m
                 WHERE m.game_id = b.game_id AND m.ply = b.ply) AS motifs
        FROM blunders b
        JOIN games g ON g.id = b.game_id
        LEFT JOIN plies prev ON prev.game_id = b.game_id AND prev.ply = b.ply - 1
        LEFT JOIN positions prev_pos ON prev_pos.key = prev.position_key
        ORDER BY g.played_on DESC, b.cost DESC
        LIMIT ?
        """,
        ("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1", limit),
    ).fetchall()
    return [
        {
            "game_id": row["game_id"],
            "ply": row["ply"],
            "kind": row["kind"],
            "cost": row["cost"],
            "san": row["san"],
            "best_uci": row["best_uci"],
            "phase": row["phase"],
            "fen": row["fen"],
            "motifs": row["motifs"],
            "game": {
                "white": row["white"],
                "black": row["black"],
                "played_on": row["played_on"],
                "result": row["result"],
            },
        }
        for row in rows
    ]


# --------------------------------------------------------------------------- #
# player replica bot (M7)
# --------------------------------------------------------------------------- #

def get_player_bot(conn: sqlite3.Connection, player: str):
    """The replica bot for a player, derived from their own games."""
    return build_player_bot(conn, player)


def best_move_uci(
    conn: sqlite3.Connection, fen: str, depth: int = 16, multipv: int = 3
) -> str:
    """The engine's top move for the side to move, as a UCI string."""
    analysis = engine.analyse(
        conn, fen, depth=depth, multipv=multipv
    )
    line = analysis.best
    if line is None or not line.uci:
        raise LookupError(f"engine returned no line for {fen}")
    return line.uci


def play_as_player(
    conn: sqlite3.Connection,
    player: str,
    fen: str,
    best_move_override: str | None = None,
) -> dict:
    """The move the player-replica bot plays at a position."""
    bot = build_player_bot(conn, player)
    board = _board(fen)
    if best_move_override is not None:
        move = chess.Move.from_uci(best_move_override)
        if move not in board.legal_moves:
            raise ValueError(f"illegal move: {best_move_override}")
    else:
        move = bot_move(bot, board, lambda f: best_move_uci(conn, f))
    return {
        "player": player,
        "fen": board.fen(),
        "side_to_move": side_to_move(board.fen()),
        "uci": move.uci(),
        "san": board.san(move),
    }


def list_players(conn: sqlite3.Connection, limit: int = 12) -> list[dict]:
    """Players in the corpus, busiest first. This is how a UI offers a choice."""
    rows = conn.execute(
        """
        WITH names AS (
            SELECT white AS name, white_elo AS elo FROM games
            WHERE white IS NOT NULL AND white <> ''
            UNION ALL
            SELECT black AS name, black_elo AS elo FROM games
            WHERE black IS NOT NULL AND black <> ''
        )
        SELECT name, COUNT(*) AS games, AVG(elo) AS rating
        FROM names GROUP BY name
        ORDER BY games DESC, name
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [
        {
            "name": row["name"],
            "games": row["games"],
            "rating": round(row["rating"]) if row["rating"] is not None else None,
        }
        for row in rows
    ]


START_KEY = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"

# The replica's book is "the position before each move the player made". Plies
# store the position *after* a move, so the before-key of ply N is the
# after-key of ply N-1, and ply 1 starts from the initial position. Counting
# in SQL keeps the page instant; `build_player_bot` produces the same number.
_BOOK_SIZE_SQL = """
WITH start(key) AS (VALUES (?))
SELECT COUNT(DISTINCT COALESCE(prev.position_key, (SELECT key FROM start))) AS n
FROM plies p
JOIN games g ON g.id = p.game_id
LEFT JOIN plies prev ON prev.game_id = p.game_id AND prev.ply = p.ply - 1
WHERE (g.white = ? AND p.side = 'w') OR (g.black = ? AND p.side = 'b')
"""

_BLUNDER_MAP_SIZE_SQL = """
WITH start(key) AS (VALUES (?))
SELECT COUNT(DISTINCT COALESCE(prev.position_key, (SELECT key FROM start))) AS n
FROM blunders b
JOIN games g ON g.id = b.game_id
JOIN plies p ON p.game_id = b.game_id AND p.ply = b.ply
LEFT JOIN plies prev ON prev.game_id = b.game_id AND prev.ply = b.ply - 1
WHERE b.kind IN ('mistake', 'blunder')
  AND ((g.white = ? AND p.side = 'w') OR (g.black = ? AND p.side = 'b'))
"""


def player_profile(conn: sqlite3.Connection, player: str) -> dict:
    """What the replica knows about one player, and how much of it is data."""
    totals = conn.execute(
        """
        SELECT COUNT(*) AS games,
               AVG(CASE WHEN white = ? THEN white_elo ELSE black_elo END) AS rating
        FROM games WHERE white = ? OR black = ?
        """,
        (player, player, player),
    ).fetchone()
    if totals is None or not totals["games"]:
        raise LookupError(f"no games for {player}")

    kinds = {
        row["kind"]: row["n"]
        for row in conn.execute(
            """
            SELECT b.kind AS kind, COUNT(*) AS n
            FROM blunders b
            JOIN games g ON g.id = b.game_id
            JOIN plies p ON p.game_id = b.game_id AND p.ply = b.ply
            WHERE (g.white = ? AND p.side = 'w')
               OR (g.black = ? AND p.side = 'b')
            GROUP BY b.kind
            """,
            (player, player),
        )
    }

    book = conn.execute(
        _BOOK_SIZE_SQL, (START_KEY, player, player)
    ).fetchone()
    blunder_map = conn.execute(
        _BLUNDER_MAP_SIZE_SQL, (START_KEY, player, player)
    ).fetchone()
    return {
        "player": player,
        "games": totals["games"],
        "rating": (
            round(totals["rating"]) if totals["rating"] is not None else None
        ),
        "book_positions": book["n"] if book else 0,
        "blunder_positions": blunder_map["n"] if blunder_map else 0,
        "kinds": {
            "blunder": kinds.get("blunder", 0),
            "mistake": kinds.get("mistake", 0),
            "inaccuracy": kinds.get("inaccuracy", 0),
        },
    }


def _game_status(board: chess.Board) -> str:
    if board.is_checkmate():
        return "checkmate"
    if board.is_stalemate():
        return "stalemate"
    if board.is_game_over():
        return "draw"
    return "active"


def bot_reply(
    conn: sqlite3.Connection,
    player: str,
    fen: str,
    move: str | None,
    bot_color: str = "black",
    depth: int = 14,
    bot: PlayerBot | None = None,
) -> dict:
    """Apply the human's move, then answer with the replica's move.

    `move` is None when the replica has the first move. The position arrives and
    leaves as a FEN, so the client never has to know chess rules. A missing
    engine is reported as `bot_stuck`, not an error: the replica has simply run
    out of the player's known positions.
    """
    if bot_color not in ("white", "black"):
        raise ValueError("bot_color must be white or black")
    board = _board(fen)
    turn = "white" if board.turn else "black"

    payload = {
        "player": player,
        "bot_color": bot_color,
        "human": None,
        "bot": None,
        "fen": board.fen(),
        "turn": turn,
        "status": "active",
        "message": None,
    }

    if move:
        if turn == bot_color:
            raise ValueError("it is the bot's turn")
        try:
            human = chess.Move.from_uci(move.strip())
        except ValueError as exc:
            raise ValueError(f"bad move: {move}") from exc
        if human not in board.legal_moves:
            raise ValueError(f"illegal move: {move}")
        human_san = board.san(human)
        board.push(human)
        payload["human"] = {"uci": human.uci(), "san": human_san}
        payload["fen"] = board.fen()
        payload["turn"] = "white" if board.turn else "black"
        payload["status"] = _game_status(board)
        if payload["status"] != "active":
            return payload
    elif turn != bot_color:
        raise ValueError("a move is required")

    bot = bot or build_player_bot(conn, player)
    try:
        chosen, source = explain_move(
            bot, board, lambda f: best_move_uci(conn, f, depth=depth)
        )
    except (
        LookupError,
        FileNotFoundError,
        chess.engine.EngineError,
        OSError,
    ):
        payload["status"] = "bot_stuck"
        payload["message"] = (
            "The replica left the player's known positions and no engine "
            "could score this one. Install Stockfish for full play."
        )
        return payload

    bot_san = board.san(chosen)
    board.push(chosen)
    payload["bot"] = {"uci": chosen.uci(), "san": bot_san, "source": source}
    payload["fen"] = board.fen()
    payload["turn"] = "white" if board.turn else "black"
    payload["status"] = _game_status(board)
    return payload
