/* Play the player-replica bot. Fetch, render 64 squares, click a move.
   No chess rules live here: the server owns legality and the bot's choice. */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const boardEl = $("bot-board");
  const playerSelect = $("bot-player");
  const colorSelect = $("bot-color");
  const turnLabel = $("turn-label");
  const selectionLabel = $("selection-label");
  const resultEl = $("result");
  const resultTitle = $("result-title");
  const resultMessage = $("result-message");
  const moveLog = $("move-log");
  const moveCount = $("move-count");
  const newBtn = $("new-game");
  const undoBtn = $("undo");

  const startFen = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1";

  const state = {
    player: playerSelect.value,
    botColor: colorSelect.value,
    fen: startFen,
    turn: "white",
    selected: null,
    busy: false,
    over: false,
    log: [],
    snapshots: [],
    board: null,
  };

  const cap = (text) => text.charAt(0).toUpperCase() + text.slice(1);
  const humanColor = () => (state.botColor === "white" ? "black" : "white");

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

  function readBoard() {
    return {
      squares: Array.from(boardEl.querySelectorAll(".sq")).map((cell) => ({
        name: cell.dataset.square,
        dark: cell.classList.contains("dark"),
        color: cell.dataset.color || null,
        type: cell.dataset.type || null,
        glyph: cell.querySelector(".piece")?.textContent || null,
      })),
    };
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

  function showResult(kind, title, message) {
    resultEl.hidden = false;
    resultEl.className = `result ${kind}`;
    resultTitle.textContent = title;
    resultMessage.textContent = message || "";
  }

  function clearResult() {
    resultEl.hidden = true;
    resultEl.className = "result";
    resultTitle.textContent = "";
    resultMessage.textContent = "";
  }

  function drawLog() {
    moveLog.innerHTML = "";
    let number = 1;
    for (let i = 0; i < state.log.length; i += 2) {
      const row = document.createElement("li");
      const no = document.createElement("span");
      no.className = "move-no";
      no.textContent = `${number}.`;
      row.appendChild(no);
      for (const entry of [state.log[i], state.log[i + 1]]) {
        if (!entry) continue;
        const san = document.createElement("span");
        san.className = `move-san ${entry.color}`;
        san.textContent = entry.san;
        row.appendChild(san);
        if (entry.source) {
          const badge = document.createElement("span");
          badge.className = `badge source-${entry.source}`;
          badge.textContent = entry.source;
          row.appendChild(badge);
        }
      }
      moveLog.appendChild(row);
      number += 1;
    }
    moveCount.textContent = `${state.log.length} plies`;
  }

  function apply(data) {
    if (data.human) {
      state.log.push({ ...data.human, color: humanColor() });
    }
    if (data.bot) {
      state.log.push({ ...data.bot, color: data.bot_color });
    }
    state.fen = data.fen;
    state.turn = data.turn;
    drawLog();
    render(data.board);
    clearSelection();

    if (data.status === "bot_stuck") {
      state.over = true;
      turnLabel.textContent = "replica stopped";
      showResult("bad", "Out of repertoire", data.message);
    } else if (data.status === "checkmate") {
      state.over = true;
      const winner = data.turn === "white" ? "Black" : "White";
      const youWin = winner.toLowerCase() === humanColor();
      turnLabel.textContent = "checkmate";
      showResult(
        youWin ? "ok" : "bad",
        "Checkmate",
        `${winner} wins${youWin ? " — you beat the replica." : "."}`
      );
    } else if (data.status === "stalemate" || data.status === "draw") {
      state.over = true;
      turnLabel.textContent = data.status;
      showResult("", cap(data.status), "The game is drawn.");
    } else {
      turnLabel.textContent = `${cap(data.turn)} to move`;
    }
    undoBtn.disabled = state.snapshots.length === 0;
  }

  async function send(move) {
    if (state.busy) return;
    state.busy = true;
    newBtn.disabled = true;
    selectionLabel.textContent = "replica thinking…";
    const point = {
      fen: state.fen,
      turn: state.turn,
      over: state.over,
      log: state.log.slice(),
      board: state.board,
    };
    try {
      const data = await api("/api/bot/move", {
        method: "POST",
        body: JSON.stringify({
          player: state.player,
          fen: state.fen,
          move: move || null,
          bot_color: state.botColor,
        }),
      });
      // Only human turns are undo targets. When the replica opens the game
      // there is no earlier human position to return to.
      if (move) state.snapshots.push(point);
      apply(data);
    } catch (error) {
      showResult("bad", "Not played", error.message);
      clearSelection();
    } finally {
      state.busy = false;
      newBtn.disabled = false;
      if (!state.selected) selectionLabel.textContent = "select a piece";
    }
  }

  function restore(point) {
    state.fen = point.fen;
    state.turn = point.turn;
    state.over = point.over;
    state.log = point.log.slice();
    clearResult();
    clearSelection();
    render(point.board);
    drawLog();
    turnLabel.textContent = `${cap(state.turn)} to move`;
    undoBtn.disabled = state.snapshots.length === 0;
  }

  function updateProfile(profile) {
    $("bot-name").textContent = profile.player;
    $("bot-sub").textContent =
      `${profile.games} games · ${profile.book_positions} book positions · ` +
      `${profile.blunder_positions} remembered mistakes`;
    const values = [
      profile.rating || "—",
      profile.games,
      profile.book_positions,
      profile.blunder_positions,
    ];
    $("bot-stats")
      .querySelectorAll("dd")
      .forEach((cell, index) => {
        cell.textContent = values[index];
      });
  }

  async function newGame() {
    state.busy = true;
    newBtn.disabled = true;
    clearResult();
    try {
      const data = await api(
        `/api/bot/start?player=${encodeURIComponent(state.player)}` +
          `&bot_color=${state.botColor}`
      );
      updateProfile(data.profile);
      state.fen = data.fen;
      state.turn = data.turn;
      state.log = [];
      state.snapshots = [];
      state.over = false;
      state.selected = null;
      render(data.board);
      drawLog();
      turnLabel.textContent = `${cap(state.turn)} to move`;
      selectionLabel.textContent = "select a piece";
      undoBtn.disabled = true;
    } catch (error) {
      showResult("bad", "Could not start", error.message);
      state.busy = false;
      newBtn.disabled = false;
      return;
    }
    state.busy = false;
    newBtn.disabled = false;
    if (state.botColor === "white") await send(null);
  }

  async function switchPlayer() {
    state.player = playerSelect.value;
    clearResult();
    try {
      updateProfile(
        await api(
          `/api/bot/profile?player=${encodeURIComponent(state.player)}`
        )
      );
    } catch (error) {
      showResult("bad", "No games for that player", error.message);
    }
    await newGame();
  }

  boardEl.addEventListener("click", (event) => {
    if (state.busy || state.over) return;
    if (state.turn !== humanColor()) return;
    const cell = event.target.closest(".sq");
    if (!cell) return;
    const name = cell.dataset.square;

    if (!state.selected) {
      if (cell.dataset.color !== humanColor()) return;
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
      uci += "q";
    }
    clearSelection();
    send(uci);
  });

  playerSelect.addEventListener("change", switchPlayer);
  colorSelect.addEventListener("change", () => {
    state.botColor = colorSelect.value;
    newGame();
  });
  newBtn.addEventListener("click", newGame);
  undoBtn.addEventListener("click", () => {
    if (state.busy || state.snapshots.length === 0) return;
    restore(state.snapshots.pop());
  });

  // The server already rendered the start position. Keep it so undo works
  // without a round trip just to redraw the initial board.
  state.board = readBoard();
  drawLog();
  if (playerSelect.value) switchPlayer();
})();
