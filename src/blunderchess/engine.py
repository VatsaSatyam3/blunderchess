"""Stockfish analysis with a Lichess cloud-eval fallback, cached in SQLite.

The engine is the oracle. Nothing in this module asks a model to guess a move:
it either runs Stockfish or reads a Stockfish result that Lichess already
computed, and the answer is stored so the same position is never paid for twice.

Scores are stored from the side-to-move point of view, which is what engines
report natively. To measure what a move cost, compare the score before the move
with the negated score after it:

    cost = score_before + score_after

A positive cost means the mover gave ground; a large positive cost is a blunder.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

import chess
import chess.engine

from blunderchess.ingest import phase_for, position_key

CLOUD_URL = "https://lichess.org/api/cloud-eval"
DEFAULT_DEPTH = 14
DEFAULT_MULTIPV = 5
USER_AGENT = "blunderchess/0.1 (github.com/satyamvatsa)"


@dataclass(frozen=True)
class EvalLine:
    """One principal variation, reduced to its first move and score."""

    rank: int
    uci: str
    score_cp: int | None
    mate_in: int | None
    pv: tuple[str, ...] = ()


@dataclass(frozen=True)
class Analysis:
    key: str
    depth: int
    engine: str
    lines: tuple[EvalLine, ...]

    @property
    def best(self) -> EvalLine | None:
        return self.lines[0] if self.lines else None


def format_score(line: EvalLine) -> str:
    """Human-readable score: '+0.24', '-1.10', '#3', or '#-2'."""
    if line.mate_in is not None:
        return f"#{line.mate_in}"
    if line.score_cp is None:
        return "?"
    pawns = line.score_cp / 100
    return f"{pawns:+.2f}"


# --------------------------------------------------------------------------- #
# cache
# --------------------------------------------------------------------------- #

def get_cached(
    conn: sqlite3.Connection, key: str, min_depth: int, multipv: int
) -> Analysis | None:
    """Return a stored analysis at least as deep as requested, or None."""
    deepest = conn.execute(
        "SELECT MAX(depth) AS depth FROM eval_lines WHERE position_key = ? AND depth >= ?",
        (key, min_depth),
    ).fetchone()
    if deepest is None or deepest["depth"] is None:
        return None

    depth = deepest["depth"]
    rows = conn.execute(
        """
        SELECT rank, uci, score_cp, mate_in, engine
        FROM eval_lines
        WHERE position_key = ? AND depth = ?
        ORDER BY rank
        """,
        (key, depth),
    ).fetchall()
    if len(rows) < multipv:
        return None

    lines = tuple(
        EvalLine(row["rank"], row["uci"], row["score_cp"], row["mate_in"])
        for row in rows[:multipv]
    )
    return Analysis(key, depth, rows[0]["engine"], lines)


def store(conn: sqlite3.Connection, analysis: Analysis) -> None:
    """Persist an analysis. Re-running replaces the rows for that depth."""
    conn.executemany(
        """
        INSERT OR REPLACE INTO eval_lines
            (position_key, depth, rank, uci, score_cp, mate_in, engine)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                analysis.key,
                analysis.depth,
                line.rank,
                line.uci,
                line.score_cp,
                line.mate_in,
                analysis.engine,
            )
            for line in analysis.lines
        ],
    )
    conn.commit()


# --------------------------------------------------------------------------- #
# local engine
# --------------------------------------------------------------------------- #

def find_engine() -> str | None:
    """Locate a Stockfish binary on PATH."""
    return shutil.which("stockfish") or shutil.which("stockfish-ubuntu")


def analyse_local(
    fen: str,
    depth: int = DEFAULT_DEPTH,
    multipv: int = DEFAULT_MULTIPV,
    engine_path: str | None = None,
    handle: chess.engine.SimpleEngine | None = None,
) -> Analysis:
    """Run Stockfish on one position.

    Pass `handle` to reuse an already running engine. Starting a process per
    position dominates the cost of reviewing a whole game.
    """
    board = chess.Board(fen)

    if handle is not None:
        infos = handle.analyse(
            board, chess.engine.Limit(depth=depth), multipv=multipv
        )
    else:
        path = engine_path or find_engine()
        if path is None:
            raise FileNotFoundError("no stockfish binary on PATH")
        with chess.engine.SimpleEngine.popen_uci(path) as engine:
            infos = engine.analyse(
                board, chess.engine.Limit(depth=depth), multipv=multipv
            )

    if isinstance(infos, dict):  # multipv=1 returns a single dict
        infos = [infos]

    lines: list[EvalLine] = []
    for rank, info in enumerate(infos, start=1):
        score = info["score"].relative  # side to move
        if score.is_mate():
            score_cp, mate_in = None, score.mate()
        else:
            score_cp, mate_in = score.score(), None
        pv = info.get("pv") or []
        if not pv:
            continue
        lines.append(
            EvalLine(
                rank,
                pv[0].uci(),
                score_cp,
                mate_in,
                tuple(move.uci() for move in pv),
            )
        )

    return Analysis(position_key(board), depth, "stockfish", tuple(lines))


# --------------------------------------------------------------------------- #
# Lichess cloud fallback
# --------------------------------------------------------------------------- #

def parse_cloud(payload: dict, key: str, multipv: int) -> Analysis:
    """Turn a Lichess cloud-eval payload into an Analysis (pure, testable)."""
    depth = int(payload.get("depth", 0))
    lines: list[EvalLine] = []
    for rank, pv in enumerate(payload.get("pvs", [])[:multipv], start=1):
        moves = str(pv.get("moves", "")).split()
        if not moves:
            continue
        lines.append(
            EvalLine(
                rank,
                moves[0],
                pv.get("cp"),
                pv.get("mate"),
                tuple(moves),
            )
        )
    return Analysis(key, depth, "lichess-cloud", tuple(lines))


def analyse_cloud(fen: str, multipv: int = DEFAULT_MULTIPV) -> Analysis:
    """Read a Stockfish result that Lichess already computed. No key required."""
    board = chess.Board(fen)
    query = urllib.parse.urlencode({"fen": board.fen(), "multiPv": multipv})
    request = urllib.request.Request(
        f"{CLOUD_URL}?{query}",
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise LookupError("position is not in the Lichess cloud") from exc
        raise
    return parse_cloud(payload, position_key(board), multipv)


# --------------------------------------------------------------------------- #
# entry point
# --------------------------------------------------------------------------- #

def ensure_position(conn: sqlite3.Connection, board: chess.Board) -> str:
    """Make sure a position row exists so an evaluation can reference it."""
    key = position_key(board)
    conn.execute(
        "INSERT OR IGNORE INTO positions (key, fen, piece_count, phase) VALUES (?, ?, ?, ?)",
        (key, board.fen(), len(board.piece_map()), phase_for(board)),
    )
    return key


def analyse(
    conn: sqlite3.Connection,
    fen: str,
    depth: int = DEFAULT_DEPTH,
    multipv: int = DEFAULT_MULTIPV,
    engine_path: str | None = None,
    handle: chess.engine.SimpleEngine | None = None,
) -> Analysis:
    """Cache-first analysis: stored result, else Stockfish, else Lichess cloud."""
    board = chess.Board(fen)
    key = position_key(board)

    cached = get_cached(conn, key, depth, multipv)
    if cached is not None:
        return cached

    try:
        analysis = analyse_local(fen, depth, multipv, engine_path, handle)
    except (FileNotFoundError, chess.engine.EngineError):
        analysis = analyse_cloud(fen, multipv)

    ensure_position(conn, board)
    store(conn, analysis)
    return analysis
