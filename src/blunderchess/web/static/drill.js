/* Drill loop. No framework, no build step: fetch, render 64 divs, check. */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const boardEl = $("drill-board");
  const moveInput = $("move-input");
  const promotion = $("promotion");
  const checkBtn = $("check");
  const hintBtn = $("hint");
  const giveupBtn = $("giveup");
  const nextBtn = $("next");
  const resultEl = $("result");
  const resultTitle = $("result-title");
  const resultMessage = $("result-message");
  const resultLine = $("result-line");
  const turnLabel = $("turn-label");
  const selectionLabel = $("selection-label");
  const motifFilter = $("filter-motif");
  const phaseFilter = $("filter-phase");

  const state = {
    puzzle: null,
    board: null,
    selected: null,
    locked: true,
  };

  const cap = (text) => text.charAt(0).toUpperCase() + text.slice(1);

  async function api(url, options = {}) {
    const response = await fetch(url, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    let data = null;
    try {
      data = await response.json();
    } catch {
      data = null;
    }
    if (!response.ok) {
      const message =
        (data && (data.error || data.detail)) || `HTTP ${response.status}`;
      throw new Error(message);
    }
    return data;
  }

  function render(board) {
    if (!board || !board.squares) return;
    state.board = board;
    boardEl.innerHTML = "";
    for (const square of board.squares) {
      const cell = document.createElement("div");
      cell.className = `sq ${square.dark ? "dark" : "light"}`;
      cell.dataset.square = square.name;
      cell.dataset.color = square.color || "";
      cell.dataset.type = square.type || "";
      if (square.glyph) {
        const piece = document.createElement("span");
        piece.className = `piece ${square.color}`;
        piece.textContent = square.glyph;
        cell.appendChild(piece);
      }
      boardEl.appendChild(cell);
    }
  }

  function clearSelection() {
    state.selected = null;
    for (const cell of boardEl.querySelectorAll(".sq.selected")) {
      cell.classList.remove("selected");
    }
    selectionLabel.textContent = "select a piece";
  }

  function selectSquare(name) {
    clearSelection();
    state.selected = name;
    const cell = boardEl.querySelector(`[data-square="${name}"]`);
    if (cell) cell.classList.add("selected");
    selectionLabel.textContent = `${name} selected — pick a destination`;
  }

  function markLast(uci) {
    if (!uci || uci.length < 4) return;
    for (const part of [uci.slice(0, 2), uci.slice(2, 4)]) {
      const cell = boardEl.querySelector(`[data-square="${part}"]`);
      if (cell) cell.classList.add("last");
    }
  }

  function showResult(kind, title, message, line) {
    resultEl.hidden = false;
    resultEl.className = `result ${kind}`;
    resultTitle.textContent = title;
    resultMessage.textContent = message || "";
    resultLine.textContent = line || "";
  }

  function clearResult() {
    resultEl.hidden = true;
    resultEl.className = "result";
    resultTitle.textContent = "";
    resultMessage.textContent = "";
    resultLine.textContent = "";
  }

  function lock() {
    state.locked = true;
    checkBtn.disabled = true;
    hintBtn.disabled = true;
    giveupBtn.disabled = true;
    nextBtn.hidden = false;
    clearSelection();
  }

  function unlock() {
    state.locked = false;
    checkBtn.disabled = false;
    hintBtn.disabled = false;
    giveupBtn.disabled = false;
    nextBtn.hidden = true;
  }

  async function updateProgress() {
    try {
      const progress = await api("/api/progress");
      const pct = progress.puzzles
        ? Math.round((100 * progress.solved) / progress.puzzles)
        : 0;
      $("progress-fill").style.width = `${pct}%`;
      $("progress-text").textContent =
        `${progress.solved}/${progress.puzzles} solved · ` +
        `${Math.round(progress.accuracy * 100)}% accuracy`;
    } catch {
      /* progress is decorative; never block a puzzle */
    }
  }

  function filters() {
    const params = new URLSearchParams();
    if (motifFilter.value) params.set("motif", motifFilter.value);
    if (phaseFilter.value) params.set("phase", phaseFilter.value);
    return params.toString();
  }

  async function loadPuzzle(id) {
    clearResult();
    lock();
    turnLabel.textContent = "loading";
    $("puzzle-title").textContent = "Fetching a puzzle…";
    $("puzzle-meta").textContent = "engine-verified positions";
    $("puzzle-source").textContent = "";
    try {
      const url = id
        ? `/api/puzzles/${encodeURIComponent(id)}`
        : `/api/puzzles/next${filters() ? "?" + filters() : ""}`;
      const puzzle = await api(url);
      state.puzzle = puzzle;
      state.selected = null;
      render(puzzle.board);
      turnLabel.textContent = `${cap(puzzle.side_to_move)} to move`;
      $("puzzle-title").textContent = "Find the move you missed.";
      $("puzzle-meta").textContent =
        `${puzzle.phase} · move ${puzzle.ply}` +
        (puzzle.seen ? " · revisiting" : "");
      $("puzzle-source").textContent =
        `${puzzle.game.white} vs ${puzzle.game.black} · ` +
        `${puzzle.game.played_on} · ${puzzle.game.result}`;
      selectionLabel.textContent = "select a piece";
      unlock();
      moveInput.focus();
    } catch (error) {
      showResult("bad", "Could not load a puzzle", error.message, "");
      turnLabel.textContent = "no puzzle";
    }
  }

  async function submit(move) {
    if (!state.puzzle || state.locked || !move.trim()) return;
    const puzzle = state.puzzle;
    try {
      const data = await api(`/api/puzzles/${puzzle.id}/check`, {
        method: "POST",
        body: JSON.stringify({ move: move.trim() }),
      });
      if (data.board_after) {
        render(data.board_after);
        markLast(data.solution_uci || data.played_uci);
      }
      turnLabel.textContent = "checked";
      if (data.correct) {
        showResult(
          "ok",
          "Correct",
          `That is the engine's move.`,
          data.line_san
        );
      } else {
        showResult(
          "bad",
          "Not the engine's move",
          `You played ${data.played}. The move was ${data.solution}.`,
          data.line_san
        );
      }
      lock();
      moveInput.value = "";
      updateProgress();
    } catch (error) {
      showResult("bad", "Try again", error.message, "");
    }
  }

  async function hint() {
    if (!state.puzzle || state.locked) return;
    try {
      const data = await api(`/api/puzzles/${state.puzzle.id}/hint`);
      showResult(
        "",
        "Hint",
        `Motif: ${data.motif || "none detected"} · ${data.phase}.`,
        `The best move clears ${data.gap_cp} cp over the second choice.`
      );
    } catch (error) {
      showResult("bad", "No hint", error.message, "");
    }
  }

  async function giveUp() {
    if (!state.puzzle || state.locked) return;
    try {
      const data = await api(`/api/puzzles/${state.puzzle.id}/give-up`, {
        method: "POST",
      });
      if (data.board_after) {
        render(data.board_after);
        markLast(data.solution_uci);
      }
      turnLabel.textContent = "revealed";
      showResult(
        "bad",
        `Solution: ${data.solution}`,
        "Recorded as an incorrect attempt. The line continues below.",
        data.line_san
      );
      lock();
      updateProgress();
    } catch (error) {
      showResult("bad", "Could not reveal", error.message, "");
    }
  }

  boardEl.addEventListener("click", (event) => {
    if (state.locked || !state.puzzle) return;
    const cell = event.target.closest(".sq");
    if (!cell) return;
    const name = cell.dataset.square;

    if (!state.selected) {
      if (cell.dataset.color !== state.puzzle.side_to_move) return;
      selectSquare(name);
      return;
    }
    if (name === state.selected) {
      clearSelection();
      return;
    }

    const from = state.selected;
    const fromCell = boardEl.querySelector(`[data-square="${from}"]`);
    let uci = from + name;
    if (
      fromCell.dataset.type === "pawn" &&
      (name[1] === "8" || name[1] === "1")
    ) {
      uci += promotion.value;
    }
    clearSelection();
    submit(uci);
  });

  checkBtn.addEventListener("click", () => submit(moveInput.value));
  moveInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      submit(moveInput.value);
    }
  });
  hintBtn.addEventListener("click", hint);
  giveupBtn.addEventListener("click", giveUp);
  nextBtn.addEventListener("click", () => {
    const url = new URL(location.href);
    url.searchParams.delete("id");
    history.replaceState({}, "", url.pathname + (url.search || ""));
    loadPuzzle(null);
  });

  for (const select of [motifFilter, phaseFilter]) {
    select.addEventListener("change", () => {
      const url = new URL(location.href);
      url.searchParams.delete("id");
      if (motifFilter.value) url.searchParams.set("motif", motifFilter.value);
      else url.searchParams.delete("motif");
      if (phaseFilter.value) url.searchParams.set("phase", phaseFilter.value);
      else url.searchParams.delete("phase");
      history.replaceState({}, "", url.pathname + (url.search || ""));
      loadPuzzle(null);
    });
  }

  const initial = new URLSearchParams(location.search);
  motifFilter.value = initial.get("motif") || "";
  phaseFilter.value = initial.get("phase") || "";
  updateProgress();
  loadPuzzle(initial.get("id"));
})();
