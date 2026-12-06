---
title: BlunderChess
emoji: ♞
colorFrom: yellow
colorTo: gray
sdk: docker
app_port: 7860
pinned: false
license: mit
short_description: Engine-verified chess puzzles from your own blunders
---

# BlunderChess

**Forge your way out of blunders.**

A live demo of a personal chess training system. Every puzzle is a position the
owner actually reached, and the solution is the move Stockfish says was missed.
No scraped tactics, and no language model grading moves — UCI strings are
compared against stored engine answers.

What to try:

- **Drill** — solve a position by clicking, or type SAN/UCI. Hints name the motif.
- **Search** — hybrid BM25 + MiniLM embeddings over every flagged move.
- **Puzzles** — the full catalogue, filterable by motif and phase.
- **Eval** — the retrieval evaluation, written by `scripts/eval_search.py`.

The demo uses a shared read/write database: anyone who solves a puzzle changes
the progress counters. That is intentional for a portfolio demo, not a
multi-tenant product.

Source: [github.com/VatsaSatyam3/blunderchess](https://github.com/VatsaSatyam3/blunderchess)
