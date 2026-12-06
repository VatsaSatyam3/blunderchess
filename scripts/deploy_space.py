#!/usr/bin/env python3
"""Assemble and upload the BlunderChess Docker Space.

    python3 scripts/deploy_space.py --dry-run
    python3 scripts/deploy_space.py --wait

The project repo stays clean: the 24 MB demo database is uploaded to the Hub as
LFS, never committed to Git. Re-running the command is safe — it overwrites the
Space with the current `src/` and data files.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Everything the image needs. `deploy/hf/README.md` becomes the Space card.
FILES = (
    "Dockerfile",
    "requirements-web.txt",
    "schema.sql",
)
TREES = ("src",)


def stage(db: Path, eval_path: Path, destination: Path) -> Path:
    destination.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        shutil.copy2(ROOT / name, destination / name)
    for name in TREES:
        shutil.copytree(
            ROOT / name,
            destination / name,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
    shutil.copy2(ROOT / "deploy" / "hf" / "README.md", destination / "README.md")
    data = destination / "data"
    data.mkdir(exist_ok=True)
    shutil.copy2(db, data / "demo.db")
    shutil.copy2(eval_path, data / "eval.json")
    return destination


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-id", default="SpartanV3/blunderchess")
    parser.add_argument("--db", default=str(ROOT / "data" / "demo.db"))
    parser.add_argument("--eval", default=str(ROOT / "data" / "eval.json"))
    parser.add_argument(
        "--dry-run", action="store_true", help="stage files but do not upload"
    )
    parser.add_argument(
        "--wait", action="store_true", help="poll the Space build until it runs"
    )
    parser.add_argument("--timeout", type=int, default=1800)
    args = parser.parse_args()

    db = Path(args.db)
    eval_path = Path(args.eval)
    if not db.exists():
        print(f"missing database: {db}", file=sys.stderr)
        return 1
    if not eval_path.exists():
        print(f"missing eval json: {eval_path}", file=sys.stderr)
        return 1

    work = Path(tempfile.mkdtemp(prefix="blunderchess-space-"))
    try:
        stage(db, eval_path, work)
        size = sum(p.stat().st_size for p in work.rglob("*") if p.is_file())
        print(f"staged {sum(1 for p in work.rglob('*') if p.is_file())} files, "
              f"{size / 1e6:.1f} MB in {work}")
        if args.dry_run:
            return 0

        from huggingface_hub import HfApi

        api = HfApi()
        api.create_repo(
            args.repo_id,
            repo_type="space",
            space_sdk="docker",
            private=False,
            exist_ok=True,
        )
        print(f"uploading to https://huggingface.co/spaces/{args.repo_id}")
        api.upload_folder(
            folder_path=str(work),
            repo_id=args.repo_id,
            repo_type="space",
            commit_message="Deploy BlunderChess web app",
            ignore_patterns=["**/__pycache__/**", "**/*.pyc"],
        )
        print(f"space: https://huggingface.co/spaces/{args.repo_id}")
        print(f"app:   https://{args.repo_id.replace('/', '-').replace('_', '-')}.hf.space")

        if args.wait:
            deadline = time.monotonic() + args.timeout
            last = None
            while time.monotonic() < deadline:
                info = api.space_info(args.repo_id)
                runtime = info.runtime
                stage_name = runtime.stage if runtime else "UNKNOWN"
                message = (runtime.raw or {}).get("errorMessage") if runtime else None
                if stage_name != last:
                    print(f"build stage: {stage_name}")
                    last = stage_name
                if stage_name in {"RUNNING", "PAUSED"}:
                    return 0
                if stage_name in {"BUILD_ERROR", "RUNTIME_ERROR", "CONFIG_ERROR"}:
                    print(f"build failed: {message}", file=sys.stderr)
                    return 1
                time.sleep(15)
            print("timed out waiting for the build", file=sys.stderr)
            return 1
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
