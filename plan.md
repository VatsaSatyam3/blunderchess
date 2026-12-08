# BlunderChess — Project Plan

> **Forge your way out of blunders.**

## Concept

A personal AI-powered chess training system. Your own blunders become the
training material. The deterministic core (Stockfish, Maia, tablebases, blunder
and style model) is authoritative; the LLM only proposes, and a verification
gate filters every claim.

## Wedge

Basic RAG retrieves semantically similar chunks, not answers. BlunderChess adds
hybrid search, reranking and verified generation, applied to one player's real
mistakes — something a generic chess site cannot do without their games.

## Architecture

```mermaid
flowchart TB
    subgraph Ingest["Ingestion"]
        PGN["PGNs / Lichess + Chess.com"]
        PUZ["Puzzle DB"]
        THEORY["Blunder / opening / endgame content"]
    end
    subgraph Core["Deterministic core — no LLM"]
        POS[("Position store")]
        SF["Stockfish"]
        TB["Tablebases"]
        MAIA["Maia rating bands"]
        PM["Blunder + style model"]
    end
    subgraph Tools["MCP server — typed tools"]
        T["analyze_position · find_blunder · build_drill"]
    end
    subgraph Orch["Orchestration"]
        AG["Agent loop / planner"]
        MEM["Memory + session state"]
    end
    subgraph Gen["Generation"]
        LLM["LLM"]
        V{"Verification gate"}
    end
    WEB["BlunderChess web app"]

    PGN --> POS
    PUZ --> POS
    THEORY --> POS
    POS --> SF
    POS --> TB
    POS --> MAIA
    POS --> PM
    SF --> T
    MAIA --> T
    PM --> T
    T --> AG
    MEM --> AG
    AG --> LLM --> V
    V -->|pass| WEB
    V -->|fail| LLM
```

## Build plan

| Milestone | Build | Definition of done |
|---|---|---|
| **M0** | Data spine ✅ | Ingest PGNs, canonical position store, "all my blunders in this structure" is queryable |
| **M1** | Engine service ✅ | Stockfish wrapper + cloud-eval fallback + cache; FEN to top-5 evals under 2s, cached |
| **M2** | Blunder review v1 ✅ | PGN in, ranked list of *your* mistakes out; you learn something from your last tournament game |
| **M3** | Blunder RAG ✅ | Hybrid search + reranking + eval set; hit@10 0.95, small-set recall@10 0.84 |
| M4 | Player model ✅ | Motifs + cost-weighted profile; it names your top weaknesses from 555 labelled moves |
| M5 | Drill agent + puzzle factory + MCP | ✅ 21 engine-verified puzzles (10% yield), drill loop, 7 MCP tools |
| M6 | Web app + deploy | ✅ FastAPI + Jinja app, eval dashboard, live on Render free |
| M7 | Player replica bot | ✅ style recipe in CLI, MCP and the web `/bot` page; policy net + held-out agreement benchmark pending |

## Curriculum mapping

| Concept | Lessons |
|---|---|
| Embeddings, vector search | 11·04, 5·* |
| Chunking, advanced RAG | 11·07, 5·23 |
| Structured outputs | 11·03, 13·04 |
| Tools and function calling | 11·09, 13·01–05 |
| MCP server | 13·06–10 |
| MCP security | 13·15–16 |
| Agent loop | 14·01 |
| Agent memory | 14·07–09 |
| Evals | 11·10, 14·30 |
| Observability | 13·20, 14·23–24 |
| Caching and cost | 11·11, 17·14 |
| Fine-tuning (optional) | 11·08 |
| Deployment | 17 |

## Eval plan

1. **Retrieval** — 50 hand-built questions, recall@k and MRR.
2. **Verification** — share of LLM claims that pass the gate.
3. **Chess quality** — recommended move in the engine's top 3; evals within tolerance.
4. **Personalization** — A/B generic vs personalised advice on your own games.

The golden set — 20 of your own games, annotated by hand — is the
highest-leverage artefact in the project.

## Decisions log

| Decision | Choice | Why |
|---|---|---|
| Name | BlunderChess | Blunder + chess in one word, domain family available |
| Storage | SQLite now, Postgres + pgvector at deploy | No local Postgres or Docker daemon; M0 is DB-agnostic |
| Vector store | SQLite FTS5 + float32 blobs + numpy | At this corpus size brute-force cosine wins; pgvector only pays off on a server. Same `search()` API either way |
| Engine authority | Stockfish is the oracle | Removes hallucinated moves entirely |
| Puzzles | Generate from *your* blunders, don't scrape a puzzle DB | Personal mistakes beat random tactics; uniqueness is engine-checked, not assumed |
| Player bot | Hybrid: opening book + Maia rating band + matched error rate | A per-player neural clone needs 5k+ games; 767 overfits. Hybrid is honest and shippable |
| Reranking | Built, but off by default | The eval says it lowers MRR@10 (0.90 → 0.78) and hit@10 (0.95 → 0.89) on this corpus. Enable per query only if that changes |
| Motifs | Static detection, conservative rules | No model guesses; a wrong label poisons retrieval and the weakness report. "Allowed fork" needed an undefended heavy target plus check to drop from 74% to 12% of moves |
| Puzzle gates | Gap ≥150 cp, reply gap ≥100 cp, score ≥ −300 | Measured 10% yield on 208 candidates. Tighter gates reject ambiguity rather than ship a bad puzzle |
| Puzzle ranking | Playable position first, cost second | The ten most expensive blunders produced zero puzzles: they happen when the game is already lost |
| Web stack | FastAPI + Jinja + vanilla JS, no build step | One process, one service layer shared with the CLIs; boards are HTML rendered from the FEN, so no chessboard dependency |
| Web API shape | JSON endpoints mirror MCP tools | An agent, a browser and a terminal must not disagree about a puzzle |
| Hosting | Free Render web service first, Docker Space as the paid upgrade | Hugging Face now returns 402 for Docker Spaces on a free account. Render's free 512 MB tier needs no card; the Docker image is kept ready for HF PRO or any Docker host |
| Embeddings on deploy | `auto`, with a visible BM25 fallback | 512 MB may not hold torch. A silent downgrade looks like broken search, so the page names the reason and keeps ranking with FTS5 |

## Current phase

M0 complete: schema, ingestion, 767 games, 15 tests.

M1 complete: `engine.py` caches Stockfish 19 analyses in `eval_lines`, falls
back to Lichess cloud eval when no binary is present. Cold depth-16 run takes
2.1s, cached run 0.14s. 26 tests total.

M2 complete: `blunders.py` replays a stored game, computes
`cost = score_before + score_after` at every ply, and classifies the loss as
inaccuracy (50+), mistake (150+) or blunder (300+). One game at depth 12 takes
about 17s. 43 tests total.

F5 shipped early: `review_game.py --pgn <file>` ingests and reviews a PGN in one
command, so a game no longer has to be imported before it can be analysed.

M3 complete: `batch_review.py` reuses one Stockfish process (7.5x faster,
2.1s per game) and assessed 50 games into 555 flagged moves.
`index_blunders.py` renders each move as a document and indexes it with FTS5
plus MiniLM embeddings; `search.py` fuses BM25 and cosine with reciprocal rank
fusion. The labelled eval (`eval_search.py`, 24 SQL-labelled queries) gives
hybrid hit@10 0.96, MRR@10 0.84, small-set recall@10 0.81. The cross-encoder
reranker is built but off by default: it lowered MRR and hit@10 on this corpus.

M4 complete: `motifs.py` labels each flagged move with engine-checkable motifs
(`allowed mate`, `hanging piece`, `missed capture`, `allowed fork`) using a
static exchange evaluation, not a model. `tag_motifs.py` tags 555 moves in
0.6s; `weaknesses.py` produces a cost-weighted profile by motif, phase, opening
and colour, capped at 10 pawns per move so mate swings cannot dominate.
Motifs are now part of each retrieval document, so `search.py "hanging piece"`
returns real hits instead of weak vector guesses. 121 fast tests, 21 opt-in
embedding tests.

M5 started: the puzzle factory is shipped. `puzzles.py` applies four
engine-checked gates (not lost, unique best move at depth 18, forced reply,
cost >= 150) to every flagged move. On 208 candidates it kept 21 puzzles
(10.1%) in 13m27s; rejections are stored in `puzzle_attempts`, so the build is
resumable and the yield is measured. The ten most expensive moves produced zero
puzzles, which is why candidates are ranked by playable score first and cost
second. `puzzles.py --list/--show/--solve` drives them from the terminal.

M5 complete: the drill loop and MCP server sit on one service layer. `drill.py`
runs an interactive session (`hint`, `skip`, `quit`) and records every legal
attempt in `drill_attempts`. `mcp_server.py` is a dependency-free stdio
JSON-RPC server exposing seven deterministic tools: `analyze_position`,
`search_blunders`, `get_weaknesses`, `next_puzzle`, `list_puzzles`,
`check_move` and `get_progress`. It is registered in `opencode.jsonc`. Puzzle
responses never include the solution, and the model is never asked to grade a
move — `check_move` compares UCI strings against the stored Stockfish answer.
The fast suite is now 198 tests (154 + 44), none of which start an engine.

M6 built: `web/` is a FastAPI app with five server-rendered pages (dashboard,
drill, search, puzzles, eval) and a JSON API that mirrors the MCP tools. The
drill board is 64 HTML squares rendered from the FEN; click-to-move, SAN/UCI
input, promotion picker, hint and give-up all hit the same `service.py`
functions as the terminal. Two deliberate choices: the client never parses a
FEN (the server sends a display board, before and after the solution), and the
reveal path hides solutions until a legal attempt is made. 19 HTTP tests run
with a temp DB and no engine or embedding model. `scripts/deploy_space.py`
stages only what the image needs and uploads a 24 MB demo DB as LFS; the local
database and PGNs stay out of Git. Browser verification: dashboard renders 7
boards, drill loads a puzzle and rejects an illegal move without recording it,
keyword search returns 8 hits in 0.00s.

Next: M7 completion — the held-out move-agreement benchmark (replica vs
Maia-at-band), then the remaining polish.

M7 surfaced two real bugs worth recording:

1. `_history` stored the start board by reference and then mutated it, so every
   key was the end position. Fixed by copying before the push.
2. `build_player_bot` re-queried every blunder inside the per-game loop, parsing
   each PGN once per blunder — O(games × blunders). A 40-ply replay took over
   ten minutes; it now builds in ~8s and the same replay finishes in 8.4s.

The M7 web surface shipped as `/bot`: a stateless `POST /api/bot/move` takes a FEN
and a human move, answers with a new FEN and the replica's move tagged
`book`/`blunder`/`engine`. The profile counts book positions in SQL (0.14s on the
766-game corpus) so the page loads instantly; the replica is built once per
process and warmed by a background thread on `/api/bot/start`.

Replay `33f3c171e89592ee`: 29 moves checked, agreement 0.97, 0 blunders replayed
(that game has no mistake/blunder flags). High agreement is expected — the book
is the game. Held-out games are the honest test.

M6 live: the web app is deployed on Render free (512 MB) and serving at
https://blunderchess.onrender.com. `render.yaml` pulls the demo database from the
`demo-m6-db` GitHub release; `BLUNDERCHESS_EMBED=auto` keeps hybrid search and
the visible BM25 fallback. Live verification: all pages 200, drill loads and
rejects illegal moves without recording, hybrid search 8 hits in 0.53s, eval
renders.
