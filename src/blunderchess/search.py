"""Hybrid retrieval over your own blunders.

Two independent rankings, fused:

* **keyword** — SQLite FTS5 with BM25 and Porter stemming. Catches the words you
  actually typed ("endgame", "fork", "queen").
* **vector** — MiniLM embeddings and cosine similarity. Catches meaning when the
  words differ ("late game collapse" vs "endgame").

Neither alone is enough. They are combined with reciprocal rank fusion, which
only needs each ranking's *order*, not comparable scores.

Storage stays SQLite on purpose: at a few thousand vectors, a brute-force
matrix multiply is faster than a client-server round trip. The same `search()`
signature can sit on pgvector later without changing callers.
"""

from __future__ import annotations

import io
import os
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, replace

import chess
import chess.pgn
import numpy as np

from blunderchess.blunders import cost_label

MODEL_NAME = "all-MiniLM-L6-v2"
CROSS_ENCODER_NAME = "cross-encoder/ms-marco-MiniLM-L-6-v2"
EMBED_DIM = 384
RRF_K = 60

# Without this, "the" matches nearly every document and poisons BM25. That is
# not a ranking signal, it is grammar.
STOPWORDS = {
    "a", "an", "and", "any", "are", "as", "at", "be", "been", "but", "by",
    "did", "do", "does", "for", "from", "game", "games", "had", "has", "have",
    "how", "i", "in", "is", "it", "its", "me", "my", "no", "not", "of", "on",
    "or", "our", "that", "the", "their", "this", "to", "was", "were", "what",
    "when", "where", "which", "who", "why", "with", "would", "you", "your",
}

_model = None
_reranker = None
_embed_error: str | None = None


def embeddings_enabled() -> bool:
    """Whether semantic search may load a model.

    The public free tier runs in 512 MB, so `BLUNDERCHESS_EMBED=off` keeps the
    process to SQLite and numpy. `auto` (the default) tries the model and
    degrades to BM25 if it cannot load.
    """
    return os.environ.get("BLUNDERCHESS_EMBED", "auto").strip().lower() != "off"


def embedding_status() -> str | None:
    """Why the last vector search was skipped, or None if it ran."""
    if not embeddings_enabled():
        return "disabled (BLUNDERCHESS_EMBED=off)"
    return _embed_error


# --------------------------------------------------------------------------- #
# embeddings
# --------------------------------------------------------------------------- #

def get_model():
    """Load MiniLM once per process. Imported lazily so search has no torch cost."""
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer

        _model = SentenceTransformer(MODEL_NAME)
    return _model


def embed(texts: list[str]) -> np.ndarray:
    vectors = get_model().encode(
        list(texts), normalize_embeddings=True, batch_size=64
    )
    return np.asarray(vectors, dtype=np.float32)


def pack(vector: np.ndarray) -> bytes:
    return np.asarray(vector, dtype=np.float32).tobytes()


def unpack(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype=np.float32)


# --------------------------------------------------------------------------- #
# reranking
# --------------------------------------------------------------------------- #

def get_reranker():
    """Load the cross-encoder once per process."""
    global _reranker
    if _reranker is None:
        from sentence_transformers import CrossEncoder

        _reranker = CrossEncoder(CROSS_ENCODER_NAME)
    return _reranker


def rerank_hits(query: str, hits: list["Hit"], scorer=None) -> list["Hit"]:
    """Reorder hits with a model that reads the query and document together.

    RRF is cheap and recall-oriented; a cross-encoder is slow but precise, so it
    only ever sees the shortlist. `scorer` is injectable for tests.
    """
    if not hits:
        return []
    if scorer is None:
        scorer = get_reranker().predict
    scores = scorer([(query, hit.text) for hit in hits])
    ranked = sorted(zip(hits, scores), key=lambda pair: -float(pair[1]))
    return [replace(hit, rerank_score=float(score)) for hit, score in ranked]


# --------------------------------------------------------------------------- #
# corpus
# --------------------------------------------------------------------------- #

_RESULTS = {"1-0": "White won", "0-1": "Black won", "1/2-1/2": "draw"}


def _best_san(board: chess.Board, uci: str | None) -> str | None:
    if not uci:
        return None
    try:
        return board.san(chess.Move.from_uci(uci))
    except ValueError:
        return None


def _text(
    row,
    side: str,
    move_no: int,
    best_san: str | None,
    opponent: str,
    motifs: list[str] | None = None,
) -> str:
    label = "White" if side == "w" else "Black"
    number = f"{move_no}." if side == "w" else f"{move_no}..."
    parts = [
        f"{row['kind']} by {label}",
        f"on move {number}",
        f"in the {row['phase']}",
        f"played {row['san']}",
    ]
    if best_san:
        parts.append(f"best was {best_san}")
    if motifs:
        parts.append("motif " + ", ".join(motifs))
    parts.append(f"cost {cost_label(row['cost'])}")
    if row["eco"]:
        parts.append(f"opening {row['eco']}")
    parts.append(f"against {opponent}")
    parts.append(_RESULTS.get(row["result"], "unfinished"))
    return ", ".join(parts) + "."


def build_documents(conn: sqlite3.Connection) -> list[dict]:
    """Render every stored blunder as one retrievable document."""
    rows = conn.execute(
        """
        SELECT b.game_id, b.ply, b.kind, b.cost, b.san, b.best_uci, b.phase,
               g.pgn, g.white, g.black, g.result, g.eco, g.played_on
        FROM blunders b
        JOIN games g ON g.id = b.game_id
        ORDER BY g.played_on DESC, b.game_id, b.ply
        """
    ).fetchall()

    by_game: dict[str, list] = defaultdict(list)
    for row in rows:
        by_game[row["game_id"]].append(row)

    motifs: dict[tuple[str, int], list[str]] = defaultdict(list)
    for row in conn.execute("SELECT game_id, ply, motif FROM blunder_motifs"):
        motifs[(row["game_id"], row["ply"])].append(row["motif"])

    documents: list[dict] = []
    for game_rows in by_game.values():
        game = chess.pgn.read_game(io.StringIO(game_rows[0]["pgn"]))
        if game is None:
            continue

        boards = [game.board()]
        board = game.board()
        for move in game.mainline_moves():
            board.push(move)
            boards.append(board.copy())

        for row in game_rows:
            ply = row["ply"]
            if not 1 <= ply < len(boards):
                continue
            before = boards[ply - 1]
            side = "w" if before.turn else "b"
            opponent = row["black"] if side == "w" else row["white"]
            move_no = before.fullmove_number
            documents.append(
                {
                    "doc_id": f"{row['game_id']}:{ply:03d}",
                    "game_id": row["game_id"],
                    "ply": ply,
                    "text": _text(
                        row,
                        side,
                        move_no,
                        _best_san(before, row["best_uci"]),
                        opponent,
                        motifs.get((row["game_id"], ply)),
                    ),
                    "fen": before.fen(),
                }
            )
    return documents


def index_documents(conn: sqlite3.Connection, rebuild: bool = False) -> dict:
    """Write documents, the FTS index and any missing embeddings."""
    documents = build_documents(conn)

    if rebuild:
        conn.execute("DELETE FROM embeddings")
        conn.execute("DELETE FROM documents_fts")
        conn.execute("DELETE FROM documents")
        conn.commit()

    current = {document["doc_id"] for document in documents}
    existing_text = {
        row["doc_id"]: row["text"]
        for row in conn.execute("SELECT doc_id, text FROM documents")
    }
    stale = set(existing_text) - current
    for doc_id in stale:
        conn.execute("DELETE FROM embeddings WHERE doc_id = ?", (doc_id,))
        conn.execute("DELETE FROM documents WHERE doc_id = ?", (doc_id,))

    conn.executemany(
        """
        INSERT INTO documents (doc_id, game_id, ply, text, fen)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(doc_id) DO UPDATE SET
            game_id = excluded.game_id,
            ply     = excluded.ply,
            text    = excluded.text,
            fen     = excluded.fen
        """,
        [
            (d["doc_id"], d["game_id"], d["ply"], d["text"], d["fen"])
            for d in documents
        ],
    )

    # FTS has no foreign keys; rebuilding it keeps it exactly in step.
    conn.execute("DELETE FROM documents_fts")
    conn.executemany(
        "INSERT INTO documents_fts (doc_id, text) VALUES (?, ?)",
        [(d["doc_id"], d["text"]) for d in documents],
    )

    embedded = {
        row[0]
        for row in conn.execute(
            "SELECT doc_id FROM embeddings WHERE model = ?", (MODEL_NAME,)
        )
    }
    todo = [
        d
        for d in documents
        if d["doc_id"] not in embedded
        or existing_text.get(d["doc_id"]) != d["text"]
    ]
    # Editing a document's text invalidates its vector. Replace, don't keep.
    changed = [d for d in todo if d["doc_id"] in embedded]
    if changed:
        conn.executemany(
            "DELETE FROM embeddings WHERE doc_id = ?",
            [(d["doc_id"],) for d in changed],
        )
    if todo:
        vectors = embed([d["text"] for d in todo])
        conn.executemany(
            "INSERT OR REPLACE INTO embeddings (doc_id, model, dim, vector) "
            "VALUES (?, ?, ?, ?)",
            [
                (d["doc_id"], MODEL_NAME, int(vector.shape[0]), pack(vector))
                for d, vector in zip(todo, vectors)
            ],
        )

    conn.commit()
    return {"documents": len(documents), "embedded": len(todo)}


# --------------------------------------------------------------------------- #
# search
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Hit:
    doc_id: str
    score: float
    text: str
    fen: str
    kind: str
    phase: str
    cost: int
    san: str
    best_uci: str | None
    game_id: str
    ply: int
    played_on: str
    white: str
    black: str
    result: str
    rerank_score: float | None = None


def query_tokens(query: str) -> list[str]:
    """Lowercase word tokens, minus stopwords; punctuation breaks FTS5 syntax."""
    return [
        token
        for token in re.findall(r"[a-z0-9]+", query.lower())
        if len(token) > 1 and token not in STOPWORDS
    ]


def keyword_ranking(conn: sqlite3.Connection, query: str, limit: int) -> list[str]:
    tokens = query_tokens(query)
    if not tokens:
        return []
    match = " OR ".join(f'"{token}"' for token in tokens)
    rows = conn.execute(
        """
        SELECT doc_id FROM documents_fts
        WHERE documents_fts MATCH ?
        ORDER BY bm25(documents_fts)
        LIMIT ?
        """,
        (match, limit),
    ).fetchall()
    return [row["doc_id"] for row in rows]


def vector_ranking(conn: sqlite3.Connection, query: str, limit: int) -> list[str]:
    global _embed_error
    if not embeddings_enabled():
        return []
    rows = conn.execute(
        "SELECT doc_id, vector FROM embeddings WHERE model = ?", (MODEL_NAME,)
    ).fetchall()
    if not rows:
        return []
    try:
        query_vector = embed([query])[0]
    except Exception as exc:  # a 512 MB host may not fit torch
        _embed_error = f"{type(exc).__name__}: {exc}"
        return []
    _embed_error = None
    matrix = np.vstack([unpack(row["vector"]) for row in rows])
    if matrix.shape[1] != query_vector.shape[0]:
        _embed_error = "stored vectors have a different dimension"
        return []
    scores = matrix @ query_vector
    order = np.argsort(-scores)[:limit]
    return [rows[index]["doc_id"] for index in order]


def fuse(rankings: list[list[str]], k: int = RRF_K) -> list[tuple[str, float]]:
    """Reciprocal rank fusion: score = sum(1 / (k + rank))."""
    scores: dict[str, float] = defaultdict(float)
    for ranking in rankings:
        for rank, doc_id in enumerate(ranking, start=1):
            scores[doc_id] += 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))


def search(
    conn: sqlite3.Connection,
    query: str,
    k: int = 10,
    use_keyword: bool = True,
    use_vector: bool = True,
    rerank: bool = False,
) -> list[Hit]:
    limit = max(30, k * 3)
    rankings: list[list[str]] = []
    if use_keyword:
        rankings.append(keyword_ranking(conn, query, limit))
    if use_vector:
        rankings.append(vector_ranking(conn, query, limit))

    fused = fuse(rankings)[:limit]
    if not fused:
        return []

    placeholders = ",".join("?" for _ in fused)
    rows = conn.execute(
        f"""
        SELECT d.doc_id, d.text, d.fen, b.game_id, b.ply, b.kind, b.cost,
               b.san, b.best_uci, b.phase, g.played_on, g.white, g.black, g.result
        FROM documents d
        JOIN blunders b ON b.game_id = d.game_id AND b.ply = d.ply
        JOIN games g ON g.id = d.game_id
        WHERE d.doc_id IN ({placeholders})
        """,
        [doc_id for doc_id, _ in fused],
    ).fetchall()
    by_id = {row["doc_id"]: row for row in rows}

    hits: list[Hit] = []
    for doc_id, score in fused:
        row = by_id.get(doc_id)
        if row is None:
            continue
        hits.append(
            Hit(
                doc_id=doc_id,
                score=score,
                text=row["text"],
                fen=row["fen"],
                kind=row["kind"],
                phase=row["phase"],
                cost=row["cost"],
                san=row["san"],
                best_uci=row["best_uci"],
                game_id=row["game_id"],
                ply=row["ply"],
                played_on=row["played_on"],
                white=row["white"],
                black=row["black"],
                result=row["result"],
            )
        )
    if rerank:
        hits = rerank_hits(query, hits)
    return hits[:k]
