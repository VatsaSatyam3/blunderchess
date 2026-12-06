-- BlunderChess M0 — canonical position store.
--
-- Targets SQLite for local development (stdlib, no server). The shapes here
-- map 1:1 onto Postgres; when M3 adds vector search the only real changes are:
--   * TEXT timestamps          -> timestamptz
--   * positions.embedding      -> vector(768) with pgvector + HNSW index
--   * INTEGER PRIMARY KEY      -> the same columns stay, just typed.
--
-- Everything joins on `positions.key` — the normalised FEN. That single key is
-- what lets the product answer "show me every time I have been in this
-- structure", which is the query the whole training product rests on.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS games (
    id            TEXT PRIMARY KEY,   -- stable hash of headers + movetext
    event         TEXT,
    site          TEXT,
    played_on     TEXT,
    round         TEXT,
    white         TEXT,
    black         TEXT,
    result        TEXT,
    white_elo     INTEGER,
    black_elo     INTEGER,
    time_control  TEXT,
    eco           TEXT,
    pgn           TEXT NOT NULL,
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

-- One row per distinct position ever seen. No clocks in the key: the same
-- structure reached by a different move order must collapse to one row.
CREATE TABLE IF NOT EXISTS positions (
    key           TEXT PRIMARY KEY,   -- "board side castling en_passant"
    fen           TEXT NOT NULL,      -- full FEN including clocks
    piece_count   INTEGER NOT NULL,
    phase         TEXT NOT NULL CHECK (phase IN ('opening', 'middlegame', 'endgame'))
);

-- One row per half-move actually played, pointing at the position it reached.
CREATE TABLE IF NOT EXISTS plies (
    game_id       TEXT NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    ply           INTEGER NOT NULL,   -- 1-based half-move index
    move_no       INTEGER NOT NULL,   -- full-move number
    side          TEXT NOT NULL CHECK (side IN ('w', 'b')),
    san           TEXT NOT NULL,
    uci           TEXT NOT NULL,
    position_key  TEXT NOT NULL REFERENCES positions(key),
    PRIMARY KEY (game_id, ply)
);

CREATE INDEX IF NOT EXISTS idx_plies_position ON plies(position_key);
CREATE INDEX IF NOT EXISTS idx_plies_uci      ON plies(uci);
CREATE INDEX IF NOT EXISTS idx_games_played   ON games(played_on);

-- M1: engine evaluations, cached so a position is analysed once.
--
-- Scores are stored from the side-to-move point of view, which is what engines
-- report natively. The cost of a move is therefore:
--     cost = score_before + score_after      (after is from the opponent's view)
-- A positive cost means the mover lost ground.
CREATE TABLE IF NOT EXISTS eval_lines (
    position_key  TEXT NOT NULL REFERENCES positions(key),
    depth         INTEGER NOT NULL,
    rank          INTEGER NOT NULL,   -- 1 = best move
    uci           TEXT NOT NULL,
    score_cp      INTEGER,            -- centipawns, null when it is mate
    mate_in       INTEGER,            -- plies/2 to mate, null otherwise
    engine        TEXT NOT NULL,      -- 'stockfish' or 'lichess-cloud'
    created_at    TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (position_key, depth, rank)
);

CREATE INDEX IF NOT EXISTS idx_eval_position ON eval_lines(position_key);

-- M2: mistakes found by comparing the eval before a move with the eval after.
--
-- `cost` is the centipawn drop for the player who moved:
--     cost = score_before + score_after
-- because score_after is measured from the opponent's point of view.
CREATE TABLE IF NOT EXISTS blunders (
    game_id    TEXT NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    ply        INTEGER NOT NULL,
    kind       TEXT NOT NULL CHECK (kind IN ('inaccuracy', 'mistake', 'blunder')),
    cost       INTEGER NOT NULL,
    san        TEXT NOT NULL,
    uci        TEXT NOT NULL,
    best_uci   TEXT,
    phase      TEXT,
    PRIMARY KEY (game_id, ply)
);

CREATE INDEX IF NOT EXISTS idx_blunders_kind ON blunders(kind);
CREATE INDEX IF NOT EXISTS idx_blunders_game ON blunders(game_id);

-- M4: engine-checkable motifs attached to each flagged move.
CREATE TABLE IF NOT EXISTS blunder_motifs (
    game_id TEXT NOT NULL,
    ply     INTEGER NOT NULL,
    motif   TEXT NOT NULL,
    PRIMARY KEY (game_id, ply, motif),
    FOREIGN KEY (game_id, ply) REFERENCES blunders(game_id, ply) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_motifs_motif ON blunder_motifs(motif);

-- M5: puzzles carved from your own blunders.
--
-- `id` is sha1(normalised FEN)[:10], so the same position reached in two games
-- is one puzzle while the id stays short enough to type. `line_uci` is the
-- engine's principal variation, not a guess.
CREATE TABLE IF NOT EXISTS puzzles (
    id           TEXT PRIMARY KEY,
    game_id      TEXT NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    ply          INTEGER NOT NULL,
    fen          TEXT NOT NULL,
    solution_uci TEXT NOT NULL,
    solution_san TEXT NOT NULL,
    line_uci     TEXT NOT NULL,
    gap_cp       INTEGER NOT NULL,
    mate_in      INTEGER,
    motif        TEXT,
    phase        TEXT,
    created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_puzzles_game ON puzzles(game_id);

-- Every candidate the factory looked at, kept or rejected, so a long build can
-- resume and so the yield rate is measurable instead of a guess.
CREATE TABLE IF NOT EXISTS puzzle_attempts (
    game_id    TEXT NOT NULL,
    ply        INTEGER NOT NULL,
    depth      INTEGER NOT NULL,
    verdict    TEXT NOT NULL,
    gap_cp     INTEGER,
    reason     TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (game_id, ply, depth),
    FOREIGN KEY (game_id, ply) REFERENCES blunders(game_id, ply) ON DELETE CASCADE
);

-- M5: drill history. A puzzle with a correct attempt drops out of `next_puzzle`
-- until the pool is exhausted, which is the simplest useful spaced-repetition
-- rule: finish the set before repeating it.
CREATE TABLE IF NOT EXISTS drill_attempts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    puzzle_id  TEXT NOT NULL REFERENCES puzzles(id) ON DELETE CASCADE,
    correct    INTEGER NOT NULL CHECK (correct IN (0, 1)),
    move       TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_drill_puzzle ON drill_attempts(puzzle_id);
CREATE INDEX IF NOT EXISTS idx_drill_correct ON drill_attempts(puzzle_id, correct);

-- M3: bookkeeping for batch review, so a long run can resume and report coverage.
CREATE TABLE IF NOT EXISTS reviews (
    game_id     TEXT NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    depth       INTEGER NOT NULL,
    side        TEXT NOT NULL DEFAULT 'both',
    mistakes    INTEGER NOT NULL DEFAULT 0,
    reviewed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (game_id, depth, side)
);

-- M3: retrieval corpus. One document per flagged move, rendered as text.
CREATE TABLE IF NOT EXISTS documents (
    doc_id  TEXT PRIMARY KEY,
    game_id TEXT NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    ply     INTEGER NOT NULL,
    text    TEXT NOT NULL,
    fen     TEXT NOT NULL
);

-- Keyword half of hybrid search. Porter stemming so "blunder" finds "blunders".
CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(
    doc_id UNINDEXED,
    text,
    tokenize = 'porter unicode61'
);

-- Dense half. Vectors are float32 blobs; brute-force cosine is instant at this size.
CREATE TABLE IF NOT EXISTS embeddings (
    doc_id TEXT PRIMARY KEY REFERENCES documents(doc_id) ON DELETE CASCADE,
    model  TEXT NOT NULL,
    dim    INTEGER NOT NULL,
    vector BLOB NOT NULL
);


