"""Turn tagged blunders into a player model.

The question is not "how many mistakes" but "which mistakes recur". This module
aggregates flagged moves by motif, phase, opening and colour, and caps the cost
per move so a single mate swing cannot drown out everything else.
"""

from __future__ import annotations

import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field

COST_CAP = 1000  # centipawns; a mate swing is severe but not 100x a blunder


@dataclass(frozen=True)
class Bucket:
    label: str
    count: int
    cost: int
    average: float


@dataclass(frozen=True)
class Profile:
    total: int
    kinds: dict[str, int]
    by_phase: list[Bucket]
    by_motif: list[Bucket]
    by_opening: list[Bucket]
    by_side: list[Bucket]
    capped_cost: int = 0

    def weaknesses(self, n: int = 3) -> list[Bucket]:
        """Motifs ranked by capped cost, then frequency."""
        return self.by_motif[:n]


def load_blunders(conn: sqlite3.Connection, user: str | None = None) -> list[dict]:
    """Every flagged move, with its motifs and the side that played it."""
    where = ""
    params: list[str] = []
    if user:
        # The user's moves: White on odd plies, Black on even plies.
        where = """
            AND ((lower(g.white) = lower(?) AND b.ply % 2 = 1)
              OR (lower(g.black) = lower(?) AND b.ply % 2 = 0))
        """
        params = [user, user]

    rows = conn.execute(
        f"""
        SELECT b.game_id, b.ply, b.kind, b.cost, b.phase,
               g.eco, g.white, g.black, g.played_on
        FROM blunders b
        JOIN games g ON g.id = b.game_id
        WHERE 1 = 1 {where}
        ORDER BY g.played_on DESC, b.game_id, b.ply
        """,
        params,
    ).fetchall()

    motifs: dict[tuple[str, int], list[str]] = defaultdict(list)
    for row in conn.execute("SELECT game_id, ply, motif FROM blunder_motifs"):
        motifs[(row["game_id"], row["ply"])].append(row["motif"])

    return [
        {
            "game_id": row["game_id"],
            "ply": row["ply"],
            "kind": row["kind"],
            "cost": row["cost"],
            "phase": row["phase"],
            "eco": row["eco"] or "unknown",
            "side": "white" if row["ply"] % 2 else "black",
            "motifs": motifs.get((row["game_id"], row["ply"]), []),
        }
        for row in rows
    ]


def _bucket(label: str, items: list[dict], cap: int) -> Bucket:
    cost = sum(min(item["cost"], cap) for item in items)
    return Bucket(label, len(items), cost, cost / len(items) if items else 0.0)


def _group(items: list[dict], keys, cap: int) -> list[Bucket]:
    groups: dict[str, list[dict]] = defaultdict(list)
    for item in items:
        for key in keys(item):
            groups[key].append(item)
    buckets = [_bucket(label, rows, cap) for label, rows in groups.items()]
    return sorted(buckets, key=lambda bucket: (-bucket.cost, -bucket.count, bucket.label))


def build_profile(
    conn: sqlite3.Connection, user: str | None = None, cap: int = COST_CAP
) -> Profile:
    items = load_blunders(conn, user)
    return Profile(
        total=len(items),
        kinds=dict(Counter(item["kind"] for item in items)),
        by_phase=_group(items, lambda item: [item["phase"]], cap),
        by_motif=_group(items, lambda item: item["motifs"], cap),
        by_opening=_group(items, lambda item: [item["eco"]], cap),
        by_side=_group(items, lambda item: [item["side"]], cap),
        capped_cost=sum(min(item["cost"], cap) for item in items),
    )
