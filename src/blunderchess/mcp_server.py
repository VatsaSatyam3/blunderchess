"""A small, dependency-free MCP server over stdio.

MCP is JSON-RPC 2.0, one object per line. This module implements the subset a
tools-only server needs:

    initialize -> tools/list -> tools/call

No third-party SDK, no framework, no network. That is deliberate: the protocol
is small enough to read in one sitting, and a chess trainer should not pull a
web stack to expose six functions.

stdout is the wire; every log line goes to stderr.
"""

from __future__ import annotations

import json
import sqlite3
import sys

from blunderchess import service

PROTOCOL_VERSIONS = (
    "2025-11-25",
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
)
SERVER_INFO = {"name": "blunderchess", "version": "0.1.0"}
INSTRUCTIONS = (
    "BlunderChess exposes deterministic chess facts from a local SQLite store. "
    "Stockfish is the only authority on moves: use analyze_position and "
    "check_move, never invent a move or a score. Use search_blunders and "
    "get_weaknesses to review history, and next_puzzle + check_move to drill. "
    "Puzzle responses never contain the solution. Use play_as_player to move "
    "as one of the stored players through the style replica."
)

TOOLS = [
    {
        "name": "analyze_position",
        "description": (
            "Run Stockfish on a FEN and return ranked lines with SAN, score and "
            "mate distance. This is the only source of truth for moves."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "fen": {"type": "string", "description": "Position in FEN."},
                "depth": {
                    "type": "integer",
                    "minimum": 8,
                    "maximum": 22,
                    "default": 16,
                },
                "multipv": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 5,
                    "default": 3,
                },
            },
            "required": ["fen"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True},
        "handler": lambda conn, args: service.analyze_position(
            conn, args["fen"], args.get("depth", 16), args.get("multipv", 3)
        ),
    },
    {
        "name": "search_blunders",
        "description": (
            "Hybrid BM25 + embedding search over this player's flagged moves. "
            "Returns the stored documents, not prose."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "k": {"type": "integer", "minimum": 1, "maximum": 50, "default": 5},
                "mode": {
                    "type": "string",
                    "enum": ["hybrid", "keyword", "vector"],
                    "default": "hybrid",
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True},
        "handler": lambda conn, args: service.search_blunders(
            conn, args["query"], args.get("k", 5), args.get("mode", "hybrid")
        ),
    },
    {
        "name": "get_weaknesses",
        "description": (
            "Cost-weighted weakness profile by motif, phase, opening and colour. "
            "Costs are capped at 10 pawns per move."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "user": {"type": "string", "description": "Optional username filter."},
                "top": {"type": "integer", "minimum": 1, "maximum": 50, "default": 5},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True},
        "handler": lambda conn, args: service.get_weaknesses(
            conn, args.get("user"), args.get("top", 5)
        ),
    },
    {
        "name": "next_puzzle",
        "description": (
            "Pick an engine-verified puzzle, preferring unsolved ones. The "
            "solution is never returned; set hint=true for the motif only."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "motif": {"type": "string"},
                "phase": {
                    "type": "string",
                    "enum": ["opening", "middlegame", "endgame"],
                },
                "hint": {"type": "boolean", "default": False},
                "exclude": {
                    "type": "array",
                    "items": {"type": "string"},
                    "maxItems": 500,
                },
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True},
        "handler": lambda conn, args: service.next_puzzle(
            conn,
            args.get("motif"),
            args.get("phase"),
            args.get("hint", False),
            args.get("exclude"),
        ),
    },
    {
        "name": "list_puzzles",
        "description": "List puzzle metadata without solutions.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "motif": {"type": "string"},
                "phase": {
                    "type": "string",
                    "enum": ["opening", "middlegame", "endgame"],
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True},
        "handler": lambda conn, args: service.list_puzzles(
            conn, args.get("motif"), args.get("phase"), args.get("limit", 20)
        ),
    },
    {
        "name": "check_move",
        "description": (
            "Check a SAN or UCI move against the stored Stockfish solution. "
            "The solution is only revealed when correct or reveal=true."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "puzzle_id": {"type": "string"},
                "move": {"type": "string"},
                "reveal": {"type": "boolean", "default": False},
            },
            "required": ["puzzle_id", "move"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False},
        "handler": lambda conn, args: service.check_move(
            conn, args["puzzle_id"], args["move"], args.get("reveal", False)
        ),
    },
    {
        "name": "get_progress",
        "description": "Drill accuracy, solved count and remaining puzzles.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True},
        "handler": lambda conn, args: service.get_progress(conn),
    },
    {
        "name": "play_as_player",
        "description": (
            "Play a move as a stored player through the style replica: their "
            "opening book, their blunders, or the engine's best move. Returns "
            "the move the bot would make, never an invented move."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "player": {"type": "string"},
                "fen": {"type": "string"},
                "best_move": {
                    "type": "string",
                    "description": "Optional move override (UCI) for testing.",
                },
            },
            "required": ["player", "fen"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True},
        "handler": lambda conn, args: service.play_as_player(
            conn, args["player"], args["fen"], args.get("best_move")
        ),
    },
]

TOOL_INDEX = {tool["name"]: tool for tool in TOOLS}


def _result(message_id, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": message_id, "result": result}


def _error(message_id, code: int, message: str) -> dict:
    return {
        "jsonrpc": "2.0",
        "id": message_id,
        "error": {"code": code, "message": message},
    }


def _tool_list() -> list[dict]:
    """The public part of a tool: no Python handler leaks onto the wire."""
    return [
        {
            key: tool[key]
            for key in ("name", "description", "inputSchema", "annotations")
            if key in tool
        }
        for tool in TOOLS
    ]


def handle_request(conn: sqlite3.Connection, message: dict) -> dict | None:
    """Handle one JSON-RPC object. Returns None for notifications."""
    method = message.get("method")
    message_id = message.get("id")
    params = message.get("params") or {}
    if not isinstance(params, dict):
        if message_id is None:
            return None
        return _error(message_id, -32602, "params must be an object")

    if method == "initialize":
        requested = params.get("protocolVersion")
        version = (
            requested if requested in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
        )
        return _result(
            message_id,
            {
                "protocolVersion": version,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
                "instructions": INSTRUCTIONS,
            },
        )

    if method in {"notifications/initialized", "notifications/cancelled"}:
        return None

    if method == "ping":
        return _result(message_id, {})

    if method == "tools/list":
        return _result(message_id, {"tools": _tool_list()})

    if method == "tools/call":
        if not isinstance(params, dict):
            return _error(message_id, -32602, "params must be an object")
        name = params.get("name")
        arguments = params.get("arguments") or {}
        tool = TOOL_INDEX.get(name)
        if tool is None:
            return _error(message_id, -32602, f"unknown tool: {name!r}")
        if not isinstance(arguments, dict):
            return _error(message_id, -32602, "arguments must be an object")
        try:
            payload = tool["handler"](conn, arguments)
        except (ValueError, LookupError, KeyError) as exc:
            return _result(
                message_id,
                {
                    "content": [{"type": "text", "text": str(exc)}],
                    "isError": True,
                },
            )
        except Exception as exc:  # never kill the transport on a tool bug
            return _result(
                message_id,
                {
                    "content": [
                        {"type": "text", "text": f"internal error: {exc}"}
                    ],
                    "isError": True,
                },
            )
        return _result(
            message_id,
            {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(payload, ensure_ascii=False),
                    }
                ]
            },
        )

    if message_id is None:
        return None  # unknown notification: ignore, per JSON-RPC
    return _error(message_id, -32601, f"method not found: {method!r}")


def serve(
    conn: sqlite3.Connection,
    stdin=None,
    stdout=None,
    stderr=None,
) -> None:
    """Read newline-delimited JSON-RPC until stdin closes."""
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    stderr = stderr or sys.stderr

    for raw in stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            response = _error(None, -32700, f"parse error: {exc}")
        else:
            if not isinstance(message, dict):
                response = _error(None, -32600, "request must be an object")
            else:
                try:
                    response = handle_request(conn, message)
                except Exception as exc:  # last line of defence
                    print(f"blunderchess mcp: {exc}", file=stderr)
                    response = _error(
                        message.get("id"), -32603, f"internal error: {exc}"
                    )
        if response is not None:
            stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            stdout.flush()
