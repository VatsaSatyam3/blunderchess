#!/usr/bin/env python3
"""Run the BlunderChess MCP server over stdio.

    python3 scripts/mcp_server.py [--db data/blunderchess.db]

Register it with an MCP client, for example in `opencode.jsonc`:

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

stdout is the JSON-RPC wire. Anything diagnostic goes to stderr, because a
single stray print would corrupt the protocol stream.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from blunderchess import mcp_server  # noqa: E402
from blunderchess.db import DEFAULT_DB, init_db  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--db",
        default=os.environ.get("BLUNDERCHESS_DB", str(DEFAULT_DB)),
    )
    args = parser.parse_args()

    conn = init_db(args.db)
    try:
        mcp_server.serve(conn)
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
