"""Carve engine-verified puzzles out of your own blunders.

A blunder is not automatically a puzzle. It has to pass four gates:

1. **Not already lost.** If you were -8 when you erred, "find the move" is not
   a puzzle, it is a post-mortem.
2. **One clearly best move.** Depth-18 multipv=3, and the top line must beat the
   second by at least 150 cp. Otherwise several answers are defensible.
3. **A forced reply.** After the solution, the opponent must have one good
   answer (or only one legal move), so the solution line is deterministic.
4. **A real mistake.** Cost >= 150 cp, i.e. a mistake or a blunder.

The engine is still the oracle: the solution is a Stockfish PV, never a guess.
`puzzle_attempts` records every candidate, kept or rejected, so the factory can
resume and so the yield rate is measured rather than assumed.
"""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass

import chess

from blunderchess import engine
from blunderchess.blunders import MATE, MISTAKE_COST, to_cp
from blunderchess.ingest import phase_for, position_key
from blunderchess.motifs import replay

MIN_GAP_CP = 150
MIN_REPLY_GAP_CP = 100
LOST_CP = -300

# Most informative first. A mate swing is the strongest thing we can say.
MOTIF_PRIORITY = ("allowed mate", "hanging piece", "missed capture", "allowed fork")


@dataclass(frozen=True)
class Candidate:
    game_id: str
    ply: int
    cost: int
    kind: str
    fen: str
    played_san: str
    best_uci: str | None
    phase: str
    motifs: tuple[str, ...] = ()
    score_hint: int | None = None

    @property
    def ref(self) -> str:
        return f"{self.game_id}:{self.ply:03d}"


@dataclass(frozen=True)
class Puzzle:
    id: str
    game_id: str
    ply: int
    fen: str
    solution_uci: str
    solution_san: str
    line_uci: str
    gap_cp: int
    mate_in: int | None
    motif: str | None
    phase: str


@dataclass(frozen=True)
class Verdict:
    status: str  # kept | no_gap | lost | ambiguous_reply | error
    reason: str
    gap_cp: int | None = None
    puzzle: Puzzle | None = None


def primary_motif(motifs: tuple[str, ...] | list[str]) -> str | None:
    """Pick the most specific motif for display. Deterministic, not random."""
    for motif in MOTIF_PRIORITY:
        if motif in motifs:
            return motif
    return None


def puzzle_id(position_key: str) -> str:
    """Short, stable id for a position. Transpositions hash to the same key."""
    return hashlib.sha1(position_key.encode()).hexdigest()[:10]


def gap_between(lines) -> int | None:
    """Centipawns between the best and second-best line, mate-aware."""
    if not lines:
        return None
    best = to_cp(lines[0])
    second = to_cp(lines[1]) if len(lines) > 1 else -MATE
    return best - second


def reply_is_forced(board: chess.Board, analysis: engine.Analysis) -> bool:
    """True when the opponent has one obvious answer after the solution."""
    if board.is_game_over():
        return True
    if board.legal_moves.count() <= 1:
        return True
    gap = gap_between(analysis.lines)
    return gap is not None and gap >= MIN_REPLY_GAP_CP


def cached_score(conn: sqlite3.Connection, board: chess.Board) -> int | None:
    """The shallow score we already paid for, if any. Free pre-filter."""
    row = conn.execute(
        """
        SELECT score_cp, mate_in FROM eval_lines
        WHERE position_key = ?
        ORDER BY depth DESC, rank
        LIMIT 1
        """,
        (position_key(board),),
    ).fetchone()
    if row is None:
        return None
    return to_cp(engine.EvalLine(1, "", row["score_cp"], row["mate_in"]))


def load_candidates(
    conn: sqlite3.Connection, min_cost: int = MISTAKE_COST
) -> list[Candidate]:
    """Every stored mistake/blunder, with the board it was played from."""
    rows = conn.execute(
        """
        SELECT b.game_id, b.ply, b.cost, b.kind, b.san, b.best_uci, b.phase,
               g.pgn
        FROM blunders b
        JOIN games g ON g.id = b.game_id
        WHERE b.cost >= ?
        ORDER BY b.cost DESC, b.game_id, b.ply
        """,
        (min_cost,),
    ).fetchall()

    motifs: dict[tuple[str, int], list[str]] = {}
    for row in conn.execute(
        "SELECT game_id, ply, motif FROM blunder_motifs ORDER BY motif"
    ):
        motifs.setdefault((row["game_id"], row["ply"]), []).append(row["motif"])

    by_game: dict[str, list] = {}
    for row in rows:
        by_game.setdefault(row["game_id"], []).append(row)

    candidates: list[Candidate] = []
    for game_id, items in by_game.items():
        pgn = items[0]["pgn"]
        boards = replay(pgn)
        for row in items:
            ply = row["ply"]
            if not 1 <= ply < len(boards):
                continue
            board = boards[ply - 1]
            candidates.append(
                Candidate(
                    game_id=game_id,
                    ply=ply,
                    cost=row["cost"],
                    kind=row["kind"],
                    fen=board.fen(),
                    played_san=row["san"],
                    best_uci=row["best_uci"],
                    phase=row["phase"] or phase_for(board),
                    motifs=tuple(motifs.get((game_id, ply), ())),
                    score_hint=cached_score(conn, board),
                )
            )
    # Positions already lost make bad puzzles, however expensive the mistake.
    # Put playable positions first so `--limit` samples the useful end.
    candidates.sort(
        key=lambda c: (
            c.score_hint is not None and c.score_hint < LOST_CP,
            -c.cost,
        )
    )
    return candidates


def make_puzzle(
    candidate: Candidate,
    board: chess.Board,
    analysis: engine.Analysis,
    gap_cp: int,
) -> Puzzle:
    best = analysis.lines[0]
    move = chess.Move.from_uci(best.uci)
    return Puzzle(
        id=puzzle_id(position_key(board)),
        game_id=candidate.game_id,
        ply=candidate.ply,
        fen=board.fen(),
        solution_uci=best.uci,
        solution_san=board.san(move),
        line_uci=" ".join(best.pv or (best.uci,)),
        gap_cp=gap_cp,
        mate_in=best.mate_in,
        motif=primary_motif(candidate.motifs),
        phase=candidate.phase,
    )


def assess(
    conn: sqlite3.Connection,
    candidate: Candidate,
    depth: int = 18,
    handle: chess.engine.SimpleEngine | None = None,
    analyse=engine.analyse,
) -> Verdict:
    """Run the four gates on one candidate. Does not write anything."""
    board = chess.Board(candidate.fen)
    analysis = analyse(conn, candidate.fen, depth=depth, multipv=3, handle=handle)
    if not analysis.lines:
        return Verdict("error", "engine returned no lines")

    best = analysis.lines[0]
    score = to_cp(best)
    if score < LOST_CP:
        return Verdict("lost", f"already lost ({score} cp)")

    gap = gap_between(analysis.lines)
    if gap is None or gap < MIN_GAP_CP:
        return Verdict("no_gap", f"gap {gap} cp < {MIN_GAP_CP}", gap_cp=gap)

    move = chess.Move.from_uci(best.uci)
    if move not in board.legal_moves:
        return Verdict("error", f"engine offered an illegal move {best.uci}")

    after = board.copy(stack=False)
    after.push(move)
    reply = analyse(conn, after.fen(), depth=depth, multipv=2, handle=handle)
    if not reply_is_forced(after, reply):
        return Verdict(
            "ambiguous_reply", "opponent has two good replies", gap_cp=gap
        )

    return Verdict(
        "kept",
        f"unique solution, gap {gap} cp",
        gap_cp=gap,
        puzzle=make_puzzle(candidate, board, analysis, gap),
    )


def attempted(
    conn: sqlite3.Connection, game_id: str, ply: int, depth: int
) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM puzzle_attempts WHERE game_id = ? AND ply = ? AND depth = ?",
            (game_id, ply, depth),
        ).fetchone()
        is not None
    )


def record_attempt(
    conn: sqlite3.Connection,
    candidate: Candidate,
    depth: int,
    verdict: Verdict,
) -> None:
    conn.execute(
        """
        INSERT OR REPLACE INTO puzzle_attempts
            (game_id, ply, depth, verdict, gap_cp, reason)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            candidate.game_id,
            candidate.ply,
            depth,
            verdict.status,
            verdict.gap_cp,
            verdict.reason,
        ),
    )


def save_puzzle(conn: sqlite3.Connection, puzzle: Puzzle) -> bool:
    """Insert, ignoring transpositions. Returns True when this row is new."""
    cursor = conn.execute(
        """
        INSERT OR IGNORE INTO puzzles
            (id, game_id, ply, fen, solution_uci, solution_san, line_uci,
             gap_cp, mate_in, motif, phase)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            puzzle.id,
            puzzle.game_id,
            puzzle.ply,
            puzzle.fen,
            puzzle.solution_uci,
            puzzle.solution_san,
            puzzle.line_uci,
            puzzle.gap_cp,
            puzzle.mate_in,
            puzzle.motif,
            puzzle.phase,
        ),
    )
    return cursor.rowcount > 0


def build(
    conn: sqlite3.Connection,
    depth: int = 18,
    min_cost: int = MISTAKE_COST,
    limit: int | None = None,
    handle: chess.engine.SimpleEngine | None = None,
    analyse=engine.analyse,
    on_candidate=None,
) -> dict:
    """Assess candidates and write puzzles + attempts. Resumable by depth."""
    pending = [
        candidate
        for candidate in load_candidates(conn, min_cost)
        if not attempted(conn, candidate.game_id, candidate.ply, depth)
    ]
    if limit is not None:
        pending = pending[:limit]

    stats = {
        "candidates": len(pending),
        "kept": 0,
        "saved": 0,
        "duplicates": 0,
        "rejected": {},
    }

    for index, candidate in enumerate(pending, start=1):
        if candidate.score_hint is not None and candidate.score_hint < LOST_CP:
            verdict = Verdict(
                "lost", f"already lost (cached {candidate.score_hint} cp)"
            )
            record_attempt(conn, candidate, depth, verdict)
            stats["rejected"]["lost"] = stats["rejected"].get("lost", 0) + 1
            conn.commit()
            if on_candidate is not None:
                on_candidate(index, len(pending), candidate, verdict)
            continue

        verdict = assess(conn, candidate, depth, handle, analyse)
        record_attempt(conn, candidate, depth, verdict)
        if verdict.puzzle is not None:
            stats["kept"] += 1
            if save_puzzle(conn, verdict.puzzle):
                stats["saved"] += 1
            else:
                stats["duplicates"] += 1
        else:
            stats["rejected"][verdict.status] = (
                stats["rejected"].get(verdict.status, 0) + 1
            )
        conn.commit()
        if on_candidate is not None:
            on_candidate(index, len(pending), candidate, verdict)

    return stats
