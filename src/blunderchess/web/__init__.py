"""The BlunderChess web app.

FastAPI + server-rendered Jinja templates + a small amount of vanilla JS. No
front-end build step and no model in the request path: pages read the same
`service` functions as the CLIs and the MCP server, so the browser can never
show a different answer from the terminal.

Run it with:

    uvicorn blunderchess.web:app --reload --port 8000
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

import chess

from blunderchess import engine, service
from blunderchess.bot import PlayerBot
from blunderchess.chessview import board_squares
from blunderchess.db import DEFAULT_DB, ROOT, connect, init_db
from blunderchess.search import embedding_status

PACKAGE = Path(__file__).resolve().parent
TEMPLATES = PACKAGE / "templates"
STATIC = PACKAGE / "static"
DEFAULT_EVAL = ROOT / "data" / "eval.json"

PHASES = ("opening", "middlegame", "endgame")
MODES = ("hybrid", "keyword", "vector")


class MoveRequest(BaseModel):
    move: str = Field(min_length=1, max_length=16)


class BotMoveRequest(BaseModel):
    player: str = Field(min_length=1, max_length=64)
    fen: str = Field(min_length=1, max_length=128)
    move: str | None = Field(default=None, max_length=16)
    bot_color: str = Field(default="black", pattern="^(white|black)$")


def _with_board(payload: dict) -> dict:
    """Attach display boards so the client never parses a FEN.

    Both the before and after boards use the solver's orientation, so revealing
    the answer does not flip the board under them.
    """
    flip = not chess.Board(payload["fen"]).turn
    payload["board"] = board_squares(payload["fen"], flip=flip)
    if payload.get("after_fen"):
        payload["board_after"] = board_squares(payload["after_fen"], flip=flip)
    return payload


def _raise(exc: Exception) -> None:
    if isinstance(exc, LookupError):
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    raise HTTPException(status_code=400, detail=str(exc)) from exc


def create_app(
    db_path: str | Path | None = None,
    eval_path: str | Path | None = None,
) -> FastAPI:
    db_file = Path(
        db_path or os.environ.get("BLUNDERCHESS_DB") or DEFAULT_DB
    ).expanduser()
    eval_file = Path(
        eval_path or os.environ.get("BLUNDERCHESS_EVAL") or DEFAULT_EVAL
    ).expanduser()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        init_db(db_file).close()
        yield

    app = FastAPI(
        title="BlunderChess",
        description="Engine-verified puzzles from your own chess blunders.",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.db_path = db_file
    app.state.eval_path = eval_file

    templates = Jinja2Templates(directory=str(TEMPLATES))
    templates.env.globals.update(
        board_squares=board_squares,
        pawns=lambda cp: f"{cp / 100:.1f}",
        app_name="BlunderChess",
    )
    app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")

    def get_db(request: Request):
        conn = connect(request.app.state.db_path)
        try:
            yield conn
        finally:
            conn.close()

    # Building a replica parses every PGN the player has, so it happens once
    # per player per process. The bot is immutable data; a new ingest needs a
    # restart, which is the same rule the engine cache follows. The lock stops
    # a warm-up thread and a first move from parsing the corpus twice.
    bot_cache: dict[str, PlayerBot] = {}
    bot_locks: dict[str, threading.Lock] = {}

    def player_bot(player: str) -> PlayerBot:
        if player in bot_cache:
            return bot_cache[player]
        lock = bot_locks.setdefault(player, threading.Lock())
        with lock:
            if player not in bot_cache:
                conn = connect(app.state.db_path)
                try:
                    bot_cache[player] = service.get_player_bot(conn, player)
                finally:
                    conn.close()
        return bot_cache[player]

    def warm_player_bot(player: str) -> None:
        try:
            player_bot(player)
        except Exception:  # warm-up is best effort, never a page failure
            pass

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        if request.url.path.startswith("/api/"):
            return JSONResponse(
                {"error": exc.detail}, status_code=exc.status_code
            )
        return templates.TemplateResponse(
            request,
            "error.html",
            {"status": exc.status_code, "message": exc.detail},
            status_code=exc.status_code,
        )

    # ------------------------------------------------------------------ pages

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request, conn: sqlite3.Connection = Depends(get_db)):
        stats = service.get_stats(conn)
        profile = service.get_weaknesses(conn, top=5)
        recent = service.recent_blunders(conn, 3)
        for item in recent:
            item["board"] = board_squares(item["fen"])
        puzzles = service.list_puzzles(conn, limit=3)
        for puzzle in puzzles:
            puzzle["board"] = board_squares(puzzle["fen"])
        hero = None
        if stats["counts"]["puzzles"]:
            try:
                hero = _with_board(service.next_puzzle(conn, hint=False))
            except LookupError:
                hero = None
        return templates.TemplateResponse(
            request,
            "index.html",
            {
                "stats": stats,
                "profile": profile,
                "recent": recent,
                "puzzles": puzzles,
                "hero": hero,
            },
        )

    @app.get("/drill", response_class=HTMLResponse)
    def drill(request: Request, conn: sqlite3.Connection = Depends(get_db)):
        stats = service.get_stats(conn)
        motifs = [
            row[0]
            for row in conn.execute(
                "SELECT DISTINCT motif FROM puzzles WHERE motif IS NOT NULL "
                "ORDER BY motif"
            )
        ]
        return templates.TemplateResponse(
            request,
            "drill.html",
            {"stats": stats, "motifs": motifs, "phases": PHASES},
        )

    @app.get("/blunders", response_class=HTMLResponse)
    def blunders(
        request: Request,
        q: str = "",
        mode: str = "hybrid",
        k: int = Query(8, ge=1, le=20),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        q = q.strip()
        mode = mode if mode in MODES else "hybrid"
        hits, elapsed, error = [], None, None
        embed_note = None
        if q:
            started = time.monotonic()
            try:
                hits = service.search_blunders(conn, q, k=k, mode=mode)
            except Exception as exc:  # a missing model should not blank the page
                error = str(exc)
            elapsed = time.monotonic() - started
            embed_note = embedding_status() if mode != "keyword" else None
            for hit in hits:
                hit["board"] = board_squares(hit["fen"])
        recent = []
        if not q:
            recent = service.recent_blunders(conn, 8)
            for item in recent:
                item["board"] = board_squares(item["fen"])
        return templates.TemplateResponse(
            request,
            "blunders.html",
            {
                "q": q,
                "mode": mode,
                "k": k,
                "modes": MODES,
                "hits": hits,
                "recent": recent,
                "elapsed": elapsed,
                "error": error,
                "embed_note": embed_note,
            },
        )

    @app.get("/puzzles", response_class=HTMLResponse)
    def puzzles(
        request: Request,
        motif: str = "",
        phase: str = "",
        conn: sqlite3.Connection = Depends(get_db),
    ):
        motif = motif.strip()
        phase = phase if phase in PHASES else ""
        rows = service.list_puzzles(
            conn, motif=motif or None, phase=phase or None, limit=50
        )
        for row in rows:
            row["board"] = board_squares(row["fen"])
        motifs = [
            row[0]
            for row in conn.execute(
                "SELECT DISTINCT motif FROM puzzles WHERE motif IS NOT NULL "
                "ORDER BY motif"
            )
        ]
        return templates.TemplateResponse(
            request,
            "puzzles.html",
            {
                "puzzles": rows,
                "motifs": motifs,
                "phases": PHASES,
                "motif": motif,
                "phase": phase,
                "stats": service.get_stats(conn),
            },
        )

    @app.get("/bot", response_class=HTMLResponse)
    def bot_page(
        request: Request,
        player: str = "",
        conn: sqlite3.Connection = Depends(get_db),
    ):
        players = service.list_players(conn, limit=12)
        chosen = player.strip() or (players[0]["name"] if players else "")
        profile, error = None, None
        if chosen:
            try:
                profile = service.player_profile(conn, chosen)
            except LookupError as exc:
                error = str(exc)
        engine_ready = engine.find_engine() is not None
        return templates.TemplateResponse(
            request,
            "bot.html",
            {
                "players": players,
                "player": chosen,
                "profile": profile,
                "error": error,
                "engine_ready": engine_ready,
                "bot_color": "black",
                "start_board": board_squares(chess.Board().fen(), flip=False),
                "stats": service.get_stats(conn),
            },
        )

    @app.get("/eval", response_class=HTMLResponse)
    def evaluation_page(
        request: Request, conn: sqlite3.Connection = Depends(get_db)
    ):
        metrics = None
        error = None
        if eval_file.exists():
            try:
                metrics = json.loads(eval_file.read_text())
            except (OSError, json.JSONDecodeError) as exc:
                error = f"could not read {eval_file.name}: {exc}"
        return templates.TemplateResponse(
            request,
            "eval.html",
            {
                "metrics": metrics,
                "error": error,
                "path": str(eval_file),
                "stats": service.get_stats(conn),
            },
        )

    # -------------------------------------------------------------- json api

    @app.get("/api/stats")
    def api_stats(conn: sqlite3.Connection = Depends(get_db)):
        return service.get_stats(conn)

    @app.get("/api/progress")
    def api_progress(conn: sqlite3.Connection = Depends(get_db)):
        return service.get_progress(conn)

    @app.get("/api/puzzles/next")
    def api_next_puzzle(
        motif: str | None = None,
        phase: str | None = None,
        hint: bool = False,
        conn: sqlite3.Connection = Depends(get_db),
    ):
        try:
            return _with_board(
                service.next_puzzle(
                    conn, motif=motif, phase=phase, hint=hint
                )
            )
        except (ValueError, LookupError) as exc:
            _raise(exc)

    @app.get("/api/puzzles/{puzzle_id}")
    def api_puzzle(
        puzzle_id: str, conn: sqlite3.Connection = Depends(get_db)
    ):
        try:
            return _with_board(service.get_puzzle(conn, puzzle_id))
        except (ValueError, LookupError) as exc:
            _raise(exc)

    @app.get("/api/puzzles/{puzzle_id}/hint")
    def api_hint(puzzle_id: str, conn: sqlite3.Connection = Depends(get_db)):
        try:
            puzzle = service.get_puzzle(conn, puzzle_id)
        except (ValueError, LookupError) as exc:
            _raise(exc)
        return {
            "motif": puzzle["motif"],
            "phase": puzzle["phase"],
            "gap_cp": puzzle["gap_cp"],
        }

    @app.post("/api/puzzles/{puzzle_id}/check")
    def api_check(
        puzzle_id: str,
        body: MoveRequest,
        conn: sqlite3.Connection = Depends(get_db),
    ):
        try:
            # The web drill teaches after a miss, so it asks for the line.
            result = service.check_move(
                conn, puzzle_id, body.move, reveal=True
            )
            return _with_board(result)
        except (ValueError, LookupError) as exc:
            _raise(exc)

    @app.post("/api/puzzles/{puzzle_id}/give-up")
    def api_give_up(
        puzzle_id: str, conn: sqlite3.Connection = Depends(get_db)
    ):
        try:
            return _with_board(service.give_up(conn, puzzle_id))
        except (ValueError, LookupError) as exc:
            _raise(exc)

    @app.get("/api/search")
    def api_search(
        q: str,
        mode: str = "hybrid",
        k: int = Query(8, ge=1, le=50),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        mode = mode if mode in MODES else "hybrid"
        try:
            return service.search_blunders(conn, q, k=k, mode=mode)
        except ValueError as exc:
            _raise(exc)

    @app.get("/api/weaknesses")
    def api_weaknesses(
        user: str | None = None,
        top: int = Query(5, ge=1, le=50),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        try:
            return service.get_weaknesses(conn, user=user, top=top)
        except ValueError as exc:
            _raise(exc)

    @app.get("/api/bot/players")
    def api_bot_players(
        limit: int = Query(12, ge=1, le=50),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        return {"players": service.list_players(conn, limit=limit)}

    @app.get("/api/bot/profile")
    def api_bot_profile(
        player: str, conn: sqlite3.Connection = Depends(get_db)
    ):
        try:
            return service.player_profile(conn, player)
        except LookupError as exc:
            _raise(exc)

    @app.get("/api/bot/start")
    def api_bot_start(
        player: str,
        bot_color: str = Query("black", pattern="^(white|black)$"),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        try:
            profile = service.player_profile(conn, player)
        except LookupError as exc:
            _raise(exc)
        board = chess.Board()
        threading.Thread(
            target=warm_player_bot, args=(player,), daemon=True
        ).start()
        return {
            "player": player,
            "bot_color": bot_color,
            "fen": board.fen(),
            "turn": "white",
            "status": "active",
            "bot": None,
            "human": None,
            "profile": profile,
            "board": board_squares(board.fen(), flip=(bot_color == "white")),
        }

    @app.post("/api/bot/move")
    def api_bot_move(
        body: BotMoveRequest, conn: sqlite3.Connection = Depends(get_db)
    ):
        try:
            payload = service.bot_reply(
                conn,
                body.player,
                body.fen,
                body.move,
                bot_color=body.bot_color,
                bot=player_bot(body.player),
            )
        except (ValueError, LookupError) as exc:
            _raise(exc)
        payload["board"] = board_squares(
            payload["fen"], flip=(body.bot_color == "white")
        )
        return payload

    @app.get("/healthz")
    def health():
        return {
            "status": "ok",
            "db": str(app.state.db_path),
            "eval": app.state.eval_path.exists(),
        }

    return app


app = create_app()
