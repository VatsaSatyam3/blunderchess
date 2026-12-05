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
| F6 | Puzzles from your blunders | "give me puzzles from these mistakes" | planned | M5 | unique-solution check |
| F7 | Semantic search over mistakes | "queen-side attacks I mishandled" | **shipped (v1)** | M3 | deeper motive queries need more motifs |
| F8 | Weakness report | "what are my top 3 weaknesses?" | **shipped (v1)** | M4 | — |
| F9 | Drill loop / MCP server | "turn that blunder into a drill" | planned | M5 | MCP tools |
| F10 | Web app | "let a friend try it" | planned | M6 | deploy |
| F11 | Player replica bot | "make a bot that plays like this player" | **research** | M7 | training data volume |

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

The feature that makes this different from a tactics app: the puzzle is a
position **you** actually reached, and the solution is the move **you** missed.

**Why a blunder is not automatically a puzzle**

A mistake can be a puzzle only if:

1. There is **one** clearly best move — the second-best must be worse by a real
   margin (start with 150 cp), otherwise "find the move" has several answers.
2. The best move is **findable**, not a 20-move deep computer resource.
3. The opponent has a **forced or near-forced reply**, so the solution line is
   deterministic.
4. It isn't a position where you were already lost — a puzzle should have
   something to save.

**How it reuses what exists**

You already store `score_before`, `best_uci`, `cost`, `fen`, `phase` for every
flagged move. The only new work is asking for `multipv=3` on candidate
positions — you already have `multipv` in `engine.analyse`.

```text
blunders table  ──►  candidate positions (cost >= 150)
                        │
                        ├─ multipv 3, depth >= 18
                        ├─ gap(best, 2nd) >= 150 cp   ──► keep
                        ├─ replay best line 2 plies   ──► forced reply?
                        └─ emit puzzle: FEN, solution SAN, motif tag
```

**Yield estimate** (to be measured, not assumed): 767 games ≈ 30k moves.
At depth 12 you averaged ~3 mistakes + ~8 inaccuracies per game, so expect
roughly 500–2000 flagged moves, of which maybe 10–20% survive filtering —
**~100–300 real puzzles from your own games.** That is a genuinely useful set.

**Acceptance criteria**

- Every puzzle has exactly one move that passes the gap test at depth ≥ 18.
- Replaying the solution never leaves the opponent with two equal replies.
- Puzzles carry `phase` and a motif tag (fork, pin, missed capture, …) where one
  can be detected.
- Duplicate positions (same `position_key`) collapse to one puzzle.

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
  union all select 'blunders', count(*) from blunders;"

# what a review looks like today
./.venv/bin/python scripts/review_game.py --list | head -5
```
