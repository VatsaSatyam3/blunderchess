# BlunderChess — Feature List

> Forge your way out of blunders.

Everything the product is meant to do, in plain language, with what each feature
needs and whether it is built. `plan.md` holds the milestones; this file holds
the **features** — the things you can actually ask for.

Legend: **shipped** · **next** · **planned** · **research**

---

## The one-sentence pitch

> Upload your games; it finds where you lost the plot, explains it, drills it,
> and you stop repeating it.

Every feature below is plumbing for that sentence.

---

## Feature table

| # | Feature | What you say | Status | Milestone | Blocked on |
|---|---|---|---|---|---|
| F1 | Import your games | "load my Chess.com / Lichess games" | **shipped** | M0 | — |
| F2 | Position store | "every time I reached this structure" | **shipped** | M0 | — |
| F3 | Engine evaluation | "what are the best moves here?" | **shipped** | M1 | — |
| F4 | Blunder review | "where did I go wrong in this game?" | **shipped** | M2 | — |
| F5 | Upload a PGN and ask | "here's tonight's game, review it" | **shipped** | M2.5 | — |
| F6 | Puzzles from your blunders | "give me puzzles from these mistakes" | **shipped (v1)** | M5 | 10% yield, engine-verified |
| F7 | Semantic search over mistakes | "queen-side attacks I mishandled" | **shipped (v1)** | M3 | deeper motive queries need more motifs |
| F8 | Weakness report | "what are my top 3 weaknesses?" | **shipped (v1)** | M4 | — |
| F9 | Drill loop / MCP server | "turn that blunder into a drill" | **shipped (v1)** | M5 | deterministic tools, no model in the loop |
| F10 | Web app | "let a friend try it" | **shipped (v1)** | M6 | public deploy via Render Blueprint |
| F11 | Player replica bot | "make a bot that plays like this player" | **shipped (v1)** | M7 | move agreement metric pending held-out games |

---

## F5 — Upload a PGN and ask about it

**Shipped**

```bash
./.venv/bin/python scripts/review_game.py --pgn games/tuesday.pgn --mine SpartanV333
```

The file is ingested (idempotently) and then reviewed, so one command takes you
from a fresh PGN to a ranked list of your mistakes. A multi-game file picks game
1 by default; `--game 2` selects another. The game stays in the store, which
means re-reviewing it later hits the eval cache instead of Stockfish.

**Still missing:** an answer in prose ("you mishandled the tension on move 21").
That is M3's retrieval layer, not a data problem.

**Honest split**

| Part of the ask | Available when |
|---|---|
| "Where did I blunder?" as a ranked list | **shipped** (M2/F5) |
| "Which game in this file?" | **shipped** (`--game N`) |
| "Where could I have played better?" as prose | M3, grounded in retrieval |
| "Show me the position" | M6 (needs a board, not more data) |

**Acceptance criteria — all met**

- ✅ `--pgn <file>` works on a file not yet in the DB.
- ✅ Only your moves are reported with `--mine`.
- ✅ Every flagged move has `san`, `best_uci`, `cost`, `kind`.
- ✅ Malformed PGN exits non-zero with no partial writes (`conn.rollback()`).

---

## F6 — Puzzles generated from your own blunders

**Shipped (v1)**

The feature that makes this different from a tactics app: the puzzle is a
position **you** actually reached, and the solution is the move **you** missed.

```bash
# build: depth 18, multipv 3, resumable
python3 scripts/build_puzzles.py --limit 20   # taste the yield first
python3 scripts/build_puzzles.py

# drill
python3 scripts/puzzles.py --list
python3 scripts/puzzles.py --show                # random puzzle, board rendered
python3 scripts/puzzles.py --solve 6ada --move "Rd8#"
python3 scripts/puzzles.py --give-up 6ada
```

**Why a blunder is not automatically a puzzle**

A flagged move becomes a puzzle only if it passes four gates:

| Gate | Rule | Why |
|---|---|---|
| Not lost | deep score ≥ −300 cp | There must be something to save |
| Unique | multipv=3, gap(best, 2nd) ≥ 150 cp | Otherwise several answers are defensible |
| Forced reply | after the solution, opponent's gap ≥ 100 cp (or one legal move) | The line must be deterministic |
| Real mistake | cost ≥ 150 cp | Inaccuracies are too small to feel like puzzles |

```text
blunders (cost >= 150)
        │
        ├─ cached depth-12 score < -300  ──► reject free, no engine call
        ├─ depth 18, multipv 3
        ├─ gap(best, 2nd) >= 150 cp      ──► else reject "no_gap"
        ├─ depth 18, multipv 2 after best ──► else reject "ambiguous_reply"
        └─ keep: FEN, solution, full PV, gap, motif, phase
```

**Measured yield (do not guess this)**

208 candidates → **21 puzzles (10.1%)** in 13m27s. Rejections:

| Verdict | Count | Share |
|---|---|---|
| `no_gap` (several equal moves) | 104 | 50% |
| `lost` (already −3 or worse) | 42 | 20% |
| `ambiguous_reply` | 41 | 20% |
| **kept** | **21** | **10%** |

That is inside the 10–20% estimate. Scaled to all 767 stored games it predicts
roughly 300 puzzles. The 21 span every motif: allowed mate 6, missed capture 4,
allowed fork 3, hanging piece 2, none 6; 15 middlegame, 5 endgame, 1 opening.

**Two design notes worth keeping**

1. Candidates are ranked by *promise*, not cost. The ten most expensive moves
   produced **zero** puzzles: the worst blunders usually happen in positions
   already lost or already hopeless, where every move is equally bad.
2. A free pre-filter uses the cached depth-12 score to reject lost positions
   before paying for a depth-18 analysis. That saved ~40 engine calls.

**Acceptance criteria — all met**

- ✅ Every puzzle has exactly one move that passes the gap test at depth ≥ 18.
- ✅ Replaying the solution leaves the opponent with one good reply (or mate).
- ✅ Puzzles carry `phase` and a motif tag where one was detected.
- ✅ Duplicate positions collapse: `id = sha1(normalised FEN)[:10]`.

---

## F8 — Weakness report

**Shipped (v1)**

```bash
./.venv/bin/python scripts/tag_motifs.py          # attach motifs (no engine)
./.venv/bin/python scripts/weaknesses.py --user SpartanV333
./.venv/bin/python scripts/weaknesses.py --json   # for a future UI
```

`tag_motifs.py` labels each flagged move with engine-checkable motifs:
**allowed mate**, **hanging piece**, **missed capture**, **allowed fork**.
`weaknesses.py` aggregates them by motif, phase, opening and colour.

**Why costs are capped at 10 pawns.** Mate swings are stored as ±10,000 cp.
Summing them raw would let 30 mate blunders outweigh 500 ordinary mistakes and
make the report useless. Each move contributes at most 1,000 cp.

**What it currently says (50 games, 555 flagged moves)**

| Motif | Moves | Capped cost |
|---|---|---|
| allowed mate | 30 | 30,000 |
| hanging piece | 59 | 23,279 |
| missed capture | 95 | 22,057 |
| allowed fork | 64 | 20,601 |

Phases: middlegame 326 moves (77,499), opening 186 (31,034), endgame 43 (11,569).
Colours: Black 298 (60,247), White 257 (59,855).

**The honest limitation.** These motifs are *static*: computed from the board,
never guessed. That makes them true when present, but conservative — it cannot
see a fork that only works after three more moves. "Allowed fork" was firing on
74% of moves until the rule demanded an *undefended* heavy target plus a check;
it now fires on 12%. A wrong label is worse than a missing one.

**Acceptance criteria — met**

- ✅ Every motif is reproducible from the stored PGN, no model involved.
- ✅ A move can carry several motifs; re-tagging is idempotent.
- ✅ The headline is cost-weighted *and* capped, not a raw count.
- ✅ The report is available as text and JSON.

---

## F9 — Drill loop and MCP server

**Shipped (v1)**

The puzzle factory produces the material; this finishes the loop. Three surfaces
sit on one service layer (`src/blunderchess/service.py`), so a terminal, a test
and an agent receive byte-identical answers.

```bash
# guided terminal loop: <move> | hint | skip | quit
python3 scripts/drill.py
python3 scripts/drill.py --phase middlegame --count 10

# MCP server over stdio, registered in opencode.jsonc
python3 scripts/mcp_server.py
```

**Tools**

| Tool | Read-only | Contract |
|---|---|---|
| `analyze_position` | yes | Stockfish lines, SAN + score + mate distance |
| `search_blunders` | yes | Hybrid/keyword/vector retrieval |
| `get_weaknesses` | yes | Cost-weighted profile |
| `next_puzzle` | yes | Never returns the solution |
| `list_puzzles` | yes | Catalogue without solutions |
| `check_move` | no | Verifies and records an attempt |
| `get_progress` | yes | Accuracy, solved, remaining |

**Why no MCP SDK**

MCP is JSON-RPC 2.0 with newline-delimited framing; a tools-only server needs
`initialize`, `tools/list`, `tools/call` and `ping`. Implementing those in ~250
lines keeps the dependency list honest and the protocol readable. stdout is the
wire, so every diagnostic goes to stderr.

**Design decisions**

1. **The model never grades.** `check_move` compares UCI strings against the
   stored Stockfish solution. An LLM can explain a motif; it cannot decide
   whether a move is right.
2. **One attempt per puzzle.** Illegal input is re-prompted (typos are free); a
   legal wrong move is recorded and the line is revealed. Skips record an
   incorrect attempt, so accuracy cannot be gamed.
3. **Unsolved puzzles first.** `next_puzzle` prefers puzzles with no correct
   attempt, then falls back to solved ones. It ignores `exclude` only when the
   filter pool would otherwise be empty, never the motif/phase filter.
4. **Shared history.** `drill_attempts` is the single source of truth for the
   CLI summary and the `get_progress` tool.

**Acceptance criteria — all met**

- ✅ A full session works from the terminal and from MCP with the same DB.
- ✅ Puzzle responses never contain `solution` or the PV.
- ✅ A wrong legal move is revealed; an illegal move is rejected without a
  recorded attempt.
- ✅ Protocol errors, tool errors and transport failures are distinguishable.
- ✅ 44 tests cover service, protocol and CLI; no network, no engine in the fast
  suite.

---

## F10 — Web app

**Shipped (v1)**

```bash
python3 scripts/web.py                 # http://127.0.0.1:8000
python3 scripts/web.py --reload
```

Three surfaces — CLI, MCP, browser — share `service.py`, so the same puzzle
receives the same verdict everywhere. The browser adds what a terminal cannot:
a clickable board and a weakness dashboard.

| Page | Job |
|---|---|
| `/` | counts, weakness bars, recent blunders, puzzle preview |
| `/drill` | click-to-move, SAN/UCI, hint, give-up, live progress |
| `/blunders` | hybrid/keyword/vector search with mini boards |
| `/puzzles` | filter by motif and phase; solutions stay hidden |
| `/eval` | the retrieval table from `data/eval.json` |

**Design decisions**

1. **No chessboard dependency.** The server sends 64 squares with a glyph,
   colour and piece type; the client only re-renders that JSON. Flipping for
   Black is a server flag, not FEN parsing in JS.
2. **Solutions reveal after one legal attempt.** `check` and `give-up` return
   the line and the board *after* the best move; `next` and `list` never do.
3. **No model in the request path.** Search loads MiniLM lazily and only when
   the query needs it. Everything else is SQL and `python-chess`.
4. **One app factory.** `create_app(db_path, eval_path)` lets tests point at a
   temp database; `BLUNDERCHESS_DB` and `BLUNDERCHESS_EVAL` do the same in a
   container.
5. **Deploy is a script or a Blueprint.** `render.yaml` builds a free 512 MB
   instance and pulls the demo DB from a GitHub release; `scripts/deploy_space.py`
   does the same for a Docker host. The public build may skip embeddings and
   says so — BM25 still ranks.

**Acceptance criteria — all met**

- ✅ Five pages render without JavaScript; the drill enhances them.
- ✅ JSON errors use `{"error": ...}`, not an HTML traceback.
- ✅ An illegal move returns 400 and records nothing.
- ✅ `next_puzzle` has a board but no solution, hint names the motif only.
- ✅ 19 HTTP tests run with no engine and no embedding model.

---

## F11 — "A bot that plays like this player"

Short answer: **feasible as a style replica, not as a true clone.** Worth
building, but be precise about what it is.

### The four ways to do it

| Approach | How | Games needed | Verdict |
|---|---|---|---|
| **Opening book replay** | Count their moves per position; play the most frequent | 50+ | ✅ easy, feels eerily accurate for 8–12 moves |
| **Rating-band net (Maia)** | Use the pretrained Maia model for their rating | 0 (pretrained) | ✅ medium, "a 1500 plays like this", not "SpartanV333 plays like this" |
| **Per-player policy fine-tune** | Train/finetune a net on only their moves | 5,000–50,000 | ⚠️ not with 767 games — it memorises, not generalises |
| **Error injection** | Match their blunder rate and phase distribution | 200+ | ✅ easy, this is what makes it *feel* like them |

### Recommended build (M7)

```text
opening book (their actual moves)
        │  until the book runs out (~move 8–12)
        ▼
Maia at their rating band
        │
        ▼
error injection: with probability = their measured
blunder rate in this phase, play a move costing
roughly their median blunder
```

**Why hybrid wins here:** you have 767 games. That's plenty for an opening
book and an error-rate profile; it is nowhere near enough to train a policy
network. The hybrid gets the *feel* right without pretending to have data you
don't.

### How you'd prove it works

Hold out 10% of their games. Ask the bot to guess their move at each position.

| Metric | Baseline (Maia at their band) | Target |
|---|---|---|
| Move agreement, plies 1–20 | measure | **beat baseline** |
| Move agreement, plies 21+ | measure | within 5 pts of baseline |
| Blunder rate per phase | — | within ±20% of the real player |

If it can't beat "Maia at the same rating", it isn't a replica — it's a
rating-band bot with extra steps. Measure before claiming.

### Cost

- New dependency: `torch` + Maia weights (~tens of MB).
- CPU inference per move is fine; no GPU needed to *play*.
- Build time: roughly 2–3 part-time weeks after M6.
- Playable from a CLI first (`play_bot.py --white SpartanV333`), UI later.

### Guardrails

- Label it **"style simulation"**, not impersonation.
- Public games only.
- Don't deploy it as a bot on Lichess/Chess.com under someone else's name —
  that's a ToS problem regardless of intent.

### Shipped in M7 (v1): the style recipe

The policy net and the Maia baseline were never required. The shipped replica
is the cheap hybrid of the three ideas above, made deterministic:

1. **Opening book** — the player's own plies, keyed by the normalised FEN before
   the move (transpositions collapse).
2. **Error injection** — at positions where the player blundered (kind
   `blunder`/`mistake`), play the move they actually played.
3. **Departure** — positions outside the book play the engine's best move.

```bash
python3 scripts/bot.py --player SpartanV333 --game 33f3c171e89592ee
python3 scripts/bot.py --player SpartanV333 --fen "<fen>" --count 3
```

- `--game` replays one of the player's real games through `bot_move` and reports
  move agreement plus how many blunders the bot replayed.
- `--fen` + `--count` plays the bot against Stockfish (bot moves as the side to
  move, engine as the opponent).

The same recipe runs in the web app at `/bot`: choose a player, take White or
Black, and click moves. The API is stateless — `POST /api/bot/move` takes a FEN
and one move and returns the new FEN plus the replica's reply, tagged `book`,
`blunder` or `engine`. The page loads instantly because the profile counts book
positions in SQL; the replica itself is built once per process (and warmed in a
background thread on `/api/bot/start`).

**Replay agreement is not a score to brag about.** Replaying a game the player
already played gives ~0.97 because the book *is* that game. The benchmark that
means something is held-out games, and it is still open, along with the policy
net and the Maia-at-band baseline.

---

## Non-goals (for now)

- A general chess engine — Stockfish already is one; we only *read* it.
- Opening theory courses — we detect your openings, we don't teach repertoire.
- Real-time play vs humans — analysis and drills only.
- Mobile app — web first (M6).

---

## How to check what exists

```bash
# what milestones are done
sed -n '/## Current phase/,$p' plan.md

# what data you have
sqlite3 data/blunderchess.db "
  select 'games', count(*) from games
  union all select 'plies', count(*) from plies
  union all select 'positions', count(*) from positions
  union all select 'evals', count(*) from eval_lines
  union all select 'blunders', count(*) from blunders
  union all select 'puzzles', count(*) from puzzles
  union all select 'drill_attempts', count(*) from drill_attempts;"

# a full drill without typing
printf 'hint\nquit\n' | ./.venv/bin/python scripts/drill.py --count 1

# what a review looks like today
./.venv/bin/python scripts/review_game.py --list | head -5
```
