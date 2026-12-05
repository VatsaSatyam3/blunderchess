"""Labelled retrieval evaluation.

Ground truth is SQL, not vibes. Each query maps to a predicate, so the relevant
set is objective and repeatable:

    "endgame blunders"  ->  phase = 'endgame' AND kind = 'blunder'

That measures whether retrieval respects the filters the words imply. It does
*not* measure paraphrase understanding — that needs human labels (M4's golden
set).

`recall@10` is capped by the size of the relevant set: if 94 documents are
relevant, ten slots can never retrieve more than 10/94. `hit@10` (success@10)
is the fair headline for broad queries; `mrr@10` says how early the first
relevant result appears.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from blunderchess.search import search


@dataclass(frozen=True)
class Case:
    query: str
    where: str


CASES = [
    Case("endgame blunders", "b.phase = 'endgame' AND b.kind = 'blunder'"),
    Case("endgame mistakes", "b.phase = 'endgame' AND b.kind = 'mistake'"),
    Case("endgame inaccuracies", "b.phase = 'endgame' AND b.kind = 'inaccuracy'"),
    Case("opening blunders", "b.phase = 'opening' AND b.kind = 'blunder'"),
    Case("opening mistakes", "b.phase = 'opening' AND b.kind = 'mistake'"),
    Case("late blunders", "b.kind = 'blunder' AND b.ply >= 80"),
    Case("early blunders", "b.kind = 'blunder' AND b.ply <= 40"),
    Case("catastrophic blunders", "b.kind = 'blunder' AND b.cost >= 500"),
    Case("cheap inaccuracies", "b.kind = 'inaccuracy' AND b.cost < 100"),
    Case("D02 blunders", "g.eco = 'D02' AND b.kind = 'blunder'"),
    Case("A40 blunders", "g.eco = 'A40' AND b.kind = 'blunder'"),
    Case("C50 mistakes", "g.eco = 'C50' AND b.kind = 'mistake'"),
    Case(
        "blunders against Nakribha",
        "(g.white = 'Nakribha' OR g.black = 'Nakribha') AND b.kind = 'blunder'",
    ),
    Case(
        "blunders against yerra",
        "(g.white = 'yerra' OR g.black = 'yerra') AND b.kind = 'blunder'",
    ),
    Case(
        "blunders against 17sushil",
        "(g.white = '17sushil' OR g.black = '17sushil') AND b.kind = 'blunder'",
    ),
    # Paraphrases: the labels stay SQL, but the words do not appear in the
    # documents. These are the cases where lexical search should struggle.
    Case(
        "throwing away the game at the end",
        "b.phase = 'endgame' AND b.kind = 'blunder'",
    ),
    Case(
        "collapsing in the middle game",
        "b.phase = 'middlegame' AND b.kind = 'blunder'",
    ),
    Case("small slips", "b.kind = 'inaccuracy' AND b.cost < 100"),
    Case(
        "mistakes right at the start",
        "b.phase = 'opening' AND b.kind = 'mistake'",
    ),
    # M4: motifs are now facts in the documents, so these stop being guesses.
    Case(
        "hanging pieces",
        "EXISTS (SELECT 1 FROM blunder_motifs m WHERE m.game_id = b.game_id "
        "AND m.ply = b.ply AND m.motif = 'hanging piece')",
    ),
    Case(
        "missed captures",
        "EXISTS (SELECT 1 FROM blunder_motifs m WHERE m.game_id = b.game_id "
        "AND m.ply = b.ply AND m.motif = 'missed capture')",
    ),
    Case(
        "forks I allowed",
        "EXISTS (SELECT 1 FROM blunder_motifs m WHERE m.game_id = b.game_id "
        "AND m.ply = b.ply AND m.motif = 'allowed fork')",
    ),
    Case(
        "left a piece undefended",
        "EXISTS (SELECT 1 FROM blunder_motifs m WHERE m.game_id = b.game_id "
        "AND m.ply = b.ply AND m.motif = 'hanging piece')",
    ),
    Case(
        "walked into a double attack",
        "EXISTS (SELECT 1 FROM blunder_motifs m WHERE m.game_id = b.game_id "
        "AND m.ply = b.ply AND m.motif = 'allowed fork')",
    ),
]

MODES = {
    "keyword": {"use_keyword": True, "use_vector": False, "rerank": False},
    "vector": {"use_keyword": False, "use_vector": True, "rerank": False},
    "hybrid": {"use_keyword": True, "use_vector": True, "rerank": False},
    "hybrid+rerank": {"use_keyword": True, "use_vector": True, "rerank": True},
}


def relevant_doc_ids(conn: sqlite3.Connection, case: Case) -> set[str]:
    """The objectively relevant documents for one query.

    `case.where` is trusted: it comes from CASES, never from user input.
    """
    rows = conn.execute(
        f"""
        SELECT d.doc_id
        FROM documents d
        JOIN blunders b ON b.game_id = d.game_id AND b.ply = d.ply
        JOIN games g ON g.id = b.game_id
        WHERE {case.where}
        """
    ).fetchall()
    return {row[0] for row in rows}


def score_ranking(
    retrieved: list[str], relevant: set[str], k: int = 10
) -> dict[str, float]:
    """Recall, precision, success and MRR for one ranked list."""
    top = list(retrieved)[:k]
    found = [doc_id for doc_id in top if doc_id in relevant]
    return {
        "recall": len(set(found)) / len(relevant) if relevant else 0.0,
        "precision": len(found) / len(top) if top else 0.0,
        "hit": 1.0 if found else 0.0,
        "mrr": next(
            (1.0 / (index + 1) for index, doc_id in enumerate(top) if doc_id in relevant),
            0.0,
        ),
        "relevant": float(len(relevant)),
    }


def evaluate(
    conn: sqlite3.Connection,
    cases: list[Case] | None = None,
    k: int = 10,
    modes: dict[str, dict] | None = None,
    on_case=None,
) -> tuple[list[Case], dict[str, list[dict[str, float]]]]:
    """Run every mode over every case that has a non-empty relevant set."""
    cases = cases or CASES
    modes = modes or MODES
    results: dict[str, list[dict[str, float]]] = {name: [] for name in modes}
    used: list[Case] = []

    for case in cases:
        relevant = relevant_doc_ids(conn, case)
        if not relevant:
            continue
        used.append(case)
        for name, kwargs in modes.items():
            hits = search(conn, case.query, k=k, **kwargs)
            results[name].append(
                score_ranking([hit.doc_id for hit in hits], relevant, k)
            )
        if on_case is not None:
            on_case(case, results)

    return used, results


def summarise(rows: list[dict[str, float]]) -> dict[str, float]:
    keys = ("recall", "precision", "hit", "mrr")
    if not rows:
        return {key: 0.0 for key in keys}
    return {key: sum(row[key] for row in rows) / len(rows) for key in keys}
