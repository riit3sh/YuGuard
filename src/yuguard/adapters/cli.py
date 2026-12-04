"""Command-line adapter. All file and console I/O lives here, never in ``yuguard.core``."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

import msgspec

from yuguard.adapters.audit_log import verify_log
from yuguard.adapters.manifest import build_manifest
from yuguard.adapters.parallel import audit_run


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


def _cmd_audit(args: argparse.Namespace) -> int:
    result = audit_run(
        Path(args.input),
        Path(args.out),
        workers=args.workers,
        policy_path=Path(args.policy) if args.policy else None,
    )
    sys.stdout.write(msgspec.json.format(msgspec.json.encode(result), indent=2).decode("utf-8") + "\n")
    return 0


def _cmd_verify_log(args: argparse.Namespace) -> int:
    problems = verify_log(Path(args.out))
    for problem in problems:
        sys.stdout.write(problem + "\n")
    sys.stdout.write("audit log intact\n" if not problems else f"{len(problems)} problem(s)\n")
    return 0 if not problems else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="yuguard", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="end-to-end run on sample data (Phase 0: manifest only)")
    run.add_argument("--out", default="out", help="output directory (default: out)")
    run.set_defaults(func=_cmd_run)

    audit = sub.add_parser("audit", help="audit a JSONL file of frames (schema in README)")
    audit.add_argument("--in", dest="input", required=True, help="input JSONL, one frame per line")
    audit.add_argument("--out", default="out", help="output directory (default: out)")
    audit.add_argument("--workers", type=int, default=1, help="worker processes / shards (default: 1)")
    audit.add_argument("--policy", default=None, help="policy YAML (default: policies/v1.yaml)")
    audit.set_defaults(func=_cmd_audit)

    verify = sub.add_parser(
        "verify-log", help="re-hash every audit chain and check it against audit_heads.json"
    )
    verify.add_argument("--out", default="out", help="output directory of an audit run (default: out)")
    verify.set_defaults(func=_cmd_verify_log)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    result: int = args.func(args)
    return result
