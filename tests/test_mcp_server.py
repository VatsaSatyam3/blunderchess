"""Protocol tests for the dependency-free MCP server.

Every exchange is a JSON-RPC object in memory; nothing starts a subprocess or
touches the network. That is the point of keeping the transport small.
"""

from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from blunderchess import mcp_server, service  # noqa: E402
from blunderchess.db import init_db  # noqa: E402


def call(conn, method: str, params=None, message_id=1):
    message = {"jsonrpc": "2.0", "id": message_id, "method": method}
    if params is not None:
        message["params"] = params
    return mcp_server.handle_request(conn, message)


class McpCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = init_db(Path(self.tmp.name) / "test.db")
        self.conn.execute(
            """
            INSERT INTO games (id, white, black, result, played_on, eco, pgn)
            VALUES ('g1', 'Me', 'Them', '1-0', '2026.01.01', 'C20', '1. e4 e5')
            """
        )
        self.conn.execute(
            """
            INSERT INTO puzzles
                (id, game_id, ply, fen, solution_uci, solution_san, line_uci,
                 gap_cp, mate_in, motif, phase)
            VALUES ('p1', 'g1', 3, '4k3/8/8/8/8/8/4P3/4K3 w - - 0 1',
                    'e2e4', 'e4', 'e2e4 e8d8', 300, NULL, 'hanging piece', 'endgame')
            """
        )
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()


class TestHandshake(McpCase):
    def test_initialize_echoes_a_supported_version(self):
        result = call(self.conn, "initialize", {"protocolVersion": "2025-06-18"})
        self.assertEqual(result["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(result["result"]["serverInfo"]["name"], "blunderchess")
        self.assertIn("tools", result["result"]["capabilities"])
        self.assertIn("Stockfish", result["result"]["instructions"])

    def test_unknown_version_falls_back_to_latest(self):
        result = call(self.conn, "initialize", {"protocolVersion": "1999-01-01"})
        self.assertEqual(
            result["result"]["protocolVersion"], mcp_server.PROTOCOL_VERSIONS[0]
        )

    def test_ping_and_notifications(self):
        self.assertEqual(call(self.conn, "ping")["result"], {})
        notification = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        self.assertIsNone(mcp_server.handle_request(self.conn, notification))

    def test_unknown_method(self):
        result = call(self.conn, "resources/list")
        self.assertEqual(result["error"]["code"], -32601)


class TestToolList(McpCase):
    def test_all_tools_are_advertised_without_python_handlers(self):
        result = call(self.conn, "tools/list")
        tools = result["result"]["tools"]
        names = {tool["name"] for tool in tools}
        self.assertEqual(
            names,
            {
                "analyze_position",
                "search_blunders",
                "get_weaknesses",
                "next_puzzle",
                "list_puzzles",
                "check_move",
                "get_progress",
                "play_as_player",
            },
        )
        for tool in tools:
            self.assertNotIn("handler", tool)
            self.assertEqual(tool["inputSchema"]["type"], "object")

    def test_read_only_annotations(self):
        tools = {tool["name"]: tool for tool in call(
            self.conn, "tools/list"
        )["result"]["tools"]}
        self.assertTrue(tools["next_puzzle"]["annotations"]["readOnlyHint"])
        self.assertFalse(tools["check_move"]["annotations"]["readOnlyHint"])


class TestToolCalls(McpCase):
    def test_get_progress_round_trip(self):
        result = call(
            self.conn,
            "tools/call",
            {"name": "get_progress", "arguments": {}},
        )
        self.assertNotIn("error", result)
        payload = json.loads(result["result"]["content"][0]["text"])
        self.assertEqual(payload["puzzles"], 1)
        self.assertEqual(payload["attempts"], 0)

    def test_check_move_updates_progress(self):
        result = call(
            self.conn,
            "tools/call",
            {"name": "check_move", "arguments": {"puzzle_id": "p1", "move": "e4"}},
        )
        payload = json.loads(result["result"]["content"][0]["text"])
        self.assertTrue(payload["correct"])
        stats = service.get_progress(self.conn)
        self.assertEqual(stats["attempts"], 1)
        self.assertEqual(stats["solved"], 1)

    def test_play_as_player_moves_the_style_bot(self):
        result = call(
            self.conn,
            "tools/call",
            {
                "name": "play_as_player",
                "arguments": {
                    "player": "Me",
                    "fen": (
                        "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
                    ),
                },
            },
        )
        self.assertNotIn("error", result)
        payload = json.loads(result["result"]["content"][0]["text"])
        self.assertEqual(payload["uci"], "e2e4")
        self.assertEqual(payload["san"], "e4")

    def test_next_puzzle_does_not_contain_the_solution(self):
        result = call(
            self.conn, "tools/call", {"name": "next_puzzle", "arguments": {}}
        )
        text = result["result"]["content"][0]["text"]
        self.assertNotIn("solution_san", text)
        self.assertNotIn("line_uci", text)

    def test_tool_errors_are_content_not_transport_errors(self):
        result = call(
            self.conn,
            "tools/call",
            {"name": "check_move", "arguments": {"puzzle_id": "p1", "move": "a1a8"}},
        )
        self.assertNotIn("error", result)
        self.assertTrue(result["result"]["isError"])
        self.assertIn("not legal", result["result"]["content"][0]["text"])

    def test_unknown_tool_is_a_protocol_error(self):
        result = call(
            self.conn, "tools/call", {"name": "delete_everything", "arguments": {}}
        )
        self.assertEqual(result["error"]["code"], -32602)

    def test_arguments_must_be_an_object(self):
        result = call(
            self.conn, "tools/call", {"name": "get_progress", "arguments": "nope"}
        )
        self.assertEqual(result["error"]["code"], -32602)

    def test_engine_is_reachable_through_the_service(self):
        payload = {
            "fen": "x",
            "side_to_move": "white",
            "depth": 8,
            "engine": "fake",
            "lines": [],
        }
        with mock.patch.object(
            mcp_server.service, "analyze_position", return_value=payload
        ):
            result = call(
                self.conn,
                "tools/call",
                {"name": "analyze_position", "arguments": {"fen": "x"}},
            )
        self.assertEqual(
            json.loads(result["result"]["content"][0]["text"])["engine"], "fake"
        )


class TestTransport(McpCase):
    def _run(self, lines: list[str]) -> list[dict]:
        stdin = io.StringIO("\n".join(lines) + "\n")
        stdout = io.StringIO()
        stderr = io.StringIO()
        mcp_server.serve(self.conn, stdin=stdin, stdout=stdout, stderr=stderr)
        return [json.loads(line) for line in stdout.getvalue().splitlines()]

    def test_blank_lines_are_ignored_and_responses_are_one_per_request(self):
        responses = self._run(
            [
                "",
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}),
                "",
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "method": "notifications/initialized",
                    }
                ),
            ]
        )
        self.assertEqual(len(responses), 1)
        self.assertEqual(responses[0]["id"], 1)

    def test_parse_error_and_non_object_request(self):
        responses = self._run(["{not json", "[]"])
        self.assertEqual(responses[0]["error"]["code"], -32700)
        self.assertEqual(responses[1]["error"]["code"], -32600)

    def test_a_broken_tool_does_not_kill_the_transport(self):
        bad = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "get_progress", "arguments": {}},
        }
        good = {"jsonrpc": "2.0", "id": 2, "method": "ping"}
        with mock.patch.object(
            mcp_server.service, "get_progress", side_effect=RuntimeError("boom")
        ):
            responses = self._run([json.dumps(bad), json.dumps(good)])
        self.assertTrue(responses[0]["result"]["isError"])
        self.assertIn("internal error", responses[0]["result"]["content"][0]["text"])
        self.assertEqual(responses[1]["result"], {})


class TestEntryPoint(unittest.TestCase):
    def test_stdio_entrypoint_keeps_stdout_clean(self):
        request = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18"},
        }
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "t.db"
            init_db(db).close()
            proc = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "scripts" / "mcp_server.py"),
                    "--db",
                    str(db),
                ],
                input=json.dumps(request) + "\n",
                capture_output=True,
                text=True,
                timeout=60,
            )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = proc.stdout.splitlines()
        self.assertEqual(len(lines), 1)  # no stray prints on the wire
        response = json.loads(lines[0])
        self.assertEqual(response["id"], 1)
        self.assertEqual(response["result"]["serverInfo"]["name"], "blunderchess")
        self.assertNotIn("Traceback", proc.stderr)


if __name__ == "__main__":
    unittest.main()
