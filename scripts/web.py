#!/usr/bin/env python3
"""Run the BlunderChess web app.

    python3 scripts/web.py                 # http://127.0.0.1:8000
    python3 scripts/web.py --port 8080
    python3 scripts/web.py --reload        # development

Set BLUNDERCHESS_DB to point at another database.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reload", action="store_true")
    args = parser.parse_args()

    import uvicorn

    uvicorn.run(
        "blunderchess.web:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
