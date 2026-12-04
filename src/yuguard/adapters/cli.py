"""Command-line adapter. All file and console I/O lives here, never in ``yuguard.core``."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

import msgspec

from yuguard.adapters.manifest import build_manifest


def _cmd_run(args: argparse.Namespace) -> int:
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = build_manifest()
    payload = msgspec.json.format(msgspec.json.encode(manifest), indent=2)
    (out_dir / "manifest.json").write_bytes(payload + b"\n")
    sys.stdout.write("YuGuard run manifest\n")
    sys.stdout.write(payload.decode("utf-8") + "\n")
    sys.stdout.write(f"wrote {out_dir / 'manifest.json'}\n")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="yuguard", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="end-to-end run on sample data (Phase 0: manifest only)")
    run.add_argument("--out", default="out", help="output directory (default: out)")
    run.set_defaults(func=_cmd_run)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    result: int = args.func(args)
    return result
