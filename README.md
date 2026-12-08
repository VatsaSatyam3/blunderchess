# BlunderChess

> **Forge your way out of blunders.**

An AI-powered chess training system that turns your own blunders into drills. The
engine is the oracle; the AI is the interface.

**Live demo:** https://blunderchess.onrender.com

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/VatsaSatyam3/blunderchess)

**Status:** M6 complete and live — web app, JSON API and eval dashboard. M5:
puzzle factory, drill loop and MCP server. See [`FEATURES.md`](FEATURES.md) for
the full feature list and what each one still needs.

## Why this exists

Basic RAG finds text that is *semantically similar* to a query, not text that
answers it. Chess makes that failure visible: "what was revenue last quarter?"
returns revenue *strategy* when the number lives in a chunk that says
"$47.2M in Q3 earnings". BlunderChess fixes it with hybrid retrieval, reranking
and a verification gate, applied to a real player's real mistakes.

## The rule

**No language model computes chess.** Every move claim is checked against
Stockfish and `python-chess` before it reaches a user. The LLM proposes; the
deterministic core disposes.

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
    subgraph Tools["MCP server"]
        T["analyze · find_blunder · build_drill"]
    end
    subgraph Orch["Orchestration"]
        AG["Agent loop"]
        MEM["Memory"]
    end
    subgraph Gen["Generation"]
        LLM["LLM"]
        V{"Verification gate"}
    end
    WEB["Web app"]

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

## Quick start

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

python3 scripts/init_db.py
python3 scripts/ingest_pgn.py data/pgn/sample.pgn
python3 -m unittest discover tests -v
```

## Getting your games

**Chess.com** needs a `User-Agent` header — a bare `curl` gets a Cloudflare
`403` page instead of data. It also returns JSON, not PGN, so the per-game
`pgn` field has to be extracted:

```bash
python3 scripts/fetch_chesscom.py YOUR_USERNAME --months 3 --out data/pgn/chesscom.pgn
python3 scripts/ingest_pgn.py data/pgn/chesscom.pgn
```

**Lichess** serves PGN directly and needs no key:

```bash
curl -o data/pgn/lichess.pgn \
  "https://lichess.org/api/games/user/YOUR_USERNAME?max=200"
python3 scripts/ingest_pgn.py data/pgn/lichess.pgn
```

Then check what landed:

```bash
python3 scripts/stats.py --user YOUR_USERNAME
```

## Review a game

```bash
# a game already in the store
python3 scripts/review_game.py --list
python3 scripts/review_game.py --game-id <id> --mine YOUR_USERNAME

# or straight from a PGN file, no prior ingest
python3 scripts/review_game.py --pgn games/tuesday.pgn --mine YOUR_USERNAME
```

`--save` writes the findings to the `blunders` table. `--depth` trades accuracy
for time (default 12).

## Search your blunders

```bash
# 50 most recent games, your moves only, one shared engine
python3 scripts/batch_review.py --limit 50 --mine YOUR_USERNAME

# build the index (FTS5 + embeddings)
python3 scripts/index_blunders.py

# hybrid search: BM25 + cosine, fused with reciprocal rank fusion
python3 scripts/search.py "endgame blunders" --k 5
```

The corpus is one document per flagged move, with phase, opening, cost, motif
tags and the engine's preferred move. `--keyword-only` and `--vector-only`
isolate each half so you can see what fusion actually buys. `--rerank` runs a
cross-encoder over the shortlist; it is off by default because the eval says it
currently hurts.

### Measure it

```bash
python3 scripts/eval_search.py
```

Ground truth is SQL, not vibes: "endgame blunders" maps to
`phase = 'endgame' AND kind = 'blunder'`. Current numbers, 24 labelled queries:

| mode | recall@10 | precision@10 | mrr@10 | hit@10 |
|---|---|---|---|---|
| keyword | 0.372 | 0.592 | 0.792 | 0.792 |
| vector | 0.322 | 0.583 | 0.794 | 0.917 |
| **hybrid** | **0.402** | **0.658** | **0.843** | **0.958** |
| hybrid + rerank | 0.403 | 0.642 | 0.792 | 0.917 |

`recall@10` is capped by relevant-set size. For queries with at most 10
relevant documents, hybrid recall@10 is **0.814**. The motif queries have 59–95
relevant documents, so 0.17 is the *maximum* recall 10 slots can reach — those
queries are retrieving a full slate.

## Name your weaknesses

```bash
# attach engine-checkable motifs: hanging piece, missed capture,
# allowed fork, allowed mate. No engine needed.
python3 scripts/tag_motifs.py --rebuild

# cost-weighted profile by motif, phase, opening and colour
python3 scripts/weaknesses.py --user YOUR_USERNAME
python3 scripts/weaknesses.py --user YOUR_USERNAME --json
```

Motifs are computed from the board, never guessed, and each move's cost is
capped at 10 pawns so one mate swing cannot define a season. On the 50-game
sample the headline is `allowed mate` (30), `hanging piece` (59),
`missed capture` (95) and `allowed fork` (64).

## Drill your own mistakes

A blunder becomes a puzzle only if it passes four engine gates: you were not
already lost (≥ −3), the best move beats the second by ≥ 150 cp at depth 18,
the opponent's reply is near-forced, and the move cost at least 150 cp.

```bash
# carve the puzzles (resumable; rejections are recorded per depth)
python3 scripts/build_puzzles.py --limit 20
python3 scripts/build_puzzles.py

# drill
python3 scripts/puzzles.py --list
python3 scripts/puzzles.py --show                 # random, board rendered
python3 scripts/puzzles.py --solve 6ada --move "Rd8#"
python3 scripts/puzzles.py --give-up 6ada

# or the guided loop: hint / skip / quit, one attempt per puzzle
python3 scripts/drill.py
python3 scripts/drill.py --phase middlegame --count 10
```

Measured on 50 reviewed games: **208 candidates → 21 puzzles (10.1%)** in
13m27s. Half were rejected for having several equally good moves, 20% because
the position was already lost, 20% because the opponent had two replies. The
ten most expensive moves produced zero puzzles — the worst blunders tend to
happen when everything is already bad.

## Try it in the browser

```bash
python3 scripts/web.py                    # http://127.0.0.1:8000
python3 scripts/web.py --reload           # development
```

The app is FastAPI + Jinja templates + vanilla JS. There is no front-end build
step, and no model in the request path: pages call the same `service.py`
functions as the CLIs and the MCP server.

| Page | What it shows |
|---|---|
| `/` | Corpus counts, weakness bars, recent blunders, puzzle preview |
| `/drill` | Click-to-move board, SAN/UCI input, hint, give up, progress |
| `/blunders` | Hybrid / keyword / vector search over flagged moves |
| `/puzzles` | Catalogue filtered by motif and phase — never solutions |
| `/eval` | Metrics from `data/eval.json` |

The JSON API mirrors the MCP tools (`/api/puzzles/next`, `/check`,
`/give-up`, `/api/search`, `/api/weaknesses`, `/api/progress`, `/api/stats`).
Boards are rendered server-side from the FEN, so the client never parses chess.

The app runs on a free Render instance (512 MB). Connect the repo as a
Blueprint and Render follows `render.yaml`, downloading the demo database from
the `demo-m6-db` release. `BLUNDERCHESS_EMBED=auto` tries MiniLM; if the
instance cannot hold torch, search says so and falls back to BM25 instead of
crashing. `Dockerfile` + `scripts/deploy_space.py` remain for a Hugging Face
PRO Space or any Docker host.

## The player-replica bot (M7)

```bash
python3 scripts/bot.py --player SpartanV333 --game 33f3c171e89592ee
python3 scripts/bot.py --player SpartanV333 --fen "<fen>" --count 3
```

The bot is a deterministic recipe over the player's own history: opening book
(entries keyed by normalised FEN before the move), error injection (play the
blunder move at positions where they erred), and engine-best departure
elsewhere. `scripts/bot.py` can replay a real game or play the bot against
Stockfish.

The same replica is playable in the app at **[/bot](https://blunderchess.onrender.com/bot)**:
pick a player, take White or Black, and each move is labelled with the rule
that chose it — `book`, `blunder`, or `engine`. The page is stateless: the
browser sends a FEN and a move, the server answers with a new FEN and the
replica's reply, so no chess rules live in JavaScript.

One honest caveat: replaying a game the player *already played* scores high
agreement (0.97 on game `33f3c171e89592ee`) because the book is that game. The
move-agreement benchmark that matters is held-out games, and that is still open.

## Use it from an agent (MCP)

`scripts/mcp_server.py` is a dependency-free MCP server over stdio. It exposes
the same service layer as the CLIs, so a terminal and an agent never disagree:

| Tool | Answer |
|---|---|
| `analyze_position` | Stockfish's ranked lines for a FEN |
| `search_blunders` | BM25 + embedding search over your mistakes |
| `get_weaknesses` | Cost-weighted weakness profile |
| `next_puzzle` | An unsolved puzzle — never with its solution |
| `list_puzzles` | Catalogue without solutions |
| `check_move` | Verify a move and record the attempt |
| `get_progress` | Solved count, accuracy, remaining puzzles |
| `play_as_player` | Move as a stored player through the style replica |

The server is already registered in [`opencode.jsonc`](opencode.jsonc). To use
it elsewhere:

```jsonc
{
  "mcp": {
    "servers": {
      "blunderchess": {
        "type": "local",
        "command": ["./.venv/bin/python", "scripts/mcp_server.py"]
      }
    }
  }
}
```

Two rules keep it honest: Stockfish is the only authority on moves, and puzzle
responses never include the solution unless the move was correct or `reveal`
was explicitly requested. `get_progress` is read from `drill_attempts`, so an
agent session and a terminal session share one history. `play_as_player` never
invents: it picks from the player's book, blunders, or the engine.

## Data model (M0)

```text
games      one row per game        id, headers, pgn
positions  one row per structure   key = normalised FEN, phase
plies      one row per half-move   game_id, ply, san, uci, position_key
```

`positions.key` drops the move clocks, so transpositions collapse to a single
row. That is the key that later answers *"show me every time I have been in this
structure."*

## Roadmap

| Milestone | Goal |
|---|---|
| **M0** ✅ | Data spine — ingest games, canonical position store |
| **M1** ✅ | Engine service — Stockfish + cache |
| **M2** ✅ | Blunder review v1 — verified report |
| **M3** ✅ | Blunder RAG — hybrid search + reranking + evals |
| **M4** ✅ | Player model — motifs, weakness report |
| **M5** ✅ | Drill agent + MCP server — 21 engine-verified puzzles |
| **M6** ✅ | Web app — FastAPI, 5 pages, JSON API, eval dashboard — [live](https://blunderchess.onrender.com) |
| M7 | Player replica bot — book + Maia band + matched error rate |

## Notes

- SQLite for local development. The schema is written to map onto Postgres +
  pgvector at M3; the swap point is `src/blunderchess/db.py`.
- `data/pgn/*.pgn` is gitignored — your games stay on your machine.
- The public demo is a Render free web service. The repo contains `render.yaml`;
  builds download the demo database from the `demo-m6-db` GitHub release. The
  24 MB file and the PGNs never enter Git.
- The demo database is shared and writable: solving a puzzle moves the public
  progress counters. That is a demo trade-off, not a multi-user design.
- The free instance sleeps after 15 idle minutes; cold wake is ~1 min and the
  first semantic query after a cold start loads MiniLM (~80 s on the 0.1 CPU
  tier). Search then runs in ~0.2 s.

## License

MIT — see [LICENSE](LICENSE).
