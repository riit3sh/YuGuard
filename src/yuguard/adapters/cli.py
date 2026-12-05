"""Command-line adapter. All file and console I/O lives here, never in ``yuguard.core``.

Console output carries counts, rule ids and metrics only: never transcript text (I1).
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import msgspec

from yuguard.adapters.audit_log import verify_log
from yuguard.adapters.bench import BenchConfig, run_bench, run_profile, short_sha, write_bench
from yuguard.adapters.evaluate import EvalReport, evaluate, write_eval
from yuguard.adapters.manifest import build_manifest
from yuguard.adapters.parallel import RunResult, audit_run
from yuguard.adapters.pipeline import PackPlan, run_pipeline
from yuguard.adapters.policy_files import default_policy_path, load_policy
from yuguard.adapters.simulate import simulate_to
from yuguard.adapters.train import CvRun, cross_validate
from yuguard.sim.pack import OUT_OF_SAMPLE_PACKS, PACK_NAMES

# Held-out calls in `yuguard run` (dev gets a quarter). Sized so a cold `make run` (image build
# included) stays under 3 minutes; `make eval` runs 20 000 for the reported scores. docs/PERF.md.
DEFAULT_RUN_CALLS: Final = 5_000
DEFAULT_SEED: Final = 20261206
_MAX_DEFAULT_WORKERS: Final = 8


def _default_workers() -> int:
    return max(1, min(os.cpu_count() or 1, _MAX_DEFAULT_WORKERS))


def _print(text: str) -> None:
    sys.stdout.write(text + "\n")


def _json(obj: object) -> str:
    return msgspec.json.format(msgspec.json.encode(obj), indent=2).decode("utf-8")


def _pct(value: float | None) -> str:
    return "   n/a" if value is None else f"{100 * value:5.1f}%"


def _eval_table(ev: EvalReport) -> list[str]:
    head = f"  {'rule':<28s} {'labelled':>8s} {'TP':>6s} {'FP':>5s} {'FN':>5s}"
    rows = [f"{head}  {'prec':>6s} {'recall':>6s} {'F1':>6s}"]
    for scored in (*ev.rules, ev.micro):
        s = scored.score
        rows.append(
            f"  {s.rule_id:<28s} {s.support:>8d} {s.tp:>6d} {s.fp:>5d} {s.fn:>5d}  "
            f"{_pct(s.precision)} {_pct(s.recall)} {_pct(s.f1)}"
        )
    return rows


def _breaker_lines(run: RunResult) -> list[str]:
    if run.breaker is None:
        return []
    lines = []
    for v in run.breaker.versions:
        rate = _pct(v.violating / v.calls if v.calls else None).strip()
        trips = f"{v.trips} trip(s)"
        if v.first_trip_after_calls is not None:
            trips += f", first after {v.first_trip_after_calls} calls"
        lines.append(
            f"  breaker {v.agent_version}: {v.calls} calls, {rate} violating; {trips}; "
            f"would refuse {v.refused} ({v.refused_violating} violating); now {v.state.value}"
        )
    return lines


def _cmd_run(args: argparse.Namespace) -> int:
    packs = [p for p in args.packs.split(",") if p]
    unknown = sorted(set(packs) - set(PACK_NAMES))
    if unknown:
        _print(f"unknown pack(s) {unknown}; choose from {list(PACK_NAMES)}")
        return 2
    # Each out-of-sample pack gets --calls; dev gets a quarter as a contrast (all of them when run alone).
    plans = [
        PackPlan(p, args.calls if p in OUT_OF_SAMPLE_PACKS or len(packs) == 1 else max(1, args.calls // 4))
        for p in packs
    ]
    _print("YuGuard end-to-end run (synthetic calls; no network)")
    report, manifest, times = run_pipeline(
        Path(args.out),
        plans,
        seed=args.seed,
        workers=args.workers,
        replicates=args.replicates,
        classifier=not args.no_classifier,
        say=_print,
        policy_path=Path(args.policy) if args.policy else None,
    )
    _print(f"code {manifest.git_sha[:12]} policy {report.policy_version} python {manifest.python}")
    for section in report.packs:
        log = "intact" if not section.audit_log_problems else f"{len(section.audit_log_problems)} problem(s)"
        _print(f"\n[{section.pack}] {section.sim.calls} calls, {section.run.frames} frames, audit log {log}")
        for row in _eval_table(section.eval):
            _print(row)
        for line in _breaker_lines(section.run):
            _print(line)
        if section.classifier is not None:
            ce, m = section.classifier, section.classifier.micro
            ece = "n/a" if ce.calibration.ece is None else f"{ce.calibration.ece:.3f}"
            _print(
                f"  classifier alone ({ce.turns} turns): precision {_pct(m.precision).strip()}, "
                f"recall {_pct(m.recall).strip()}, F1 {_pct(m.f1).strip()}, ECE {ece}"
            )
    _print(f"\ntotal {sum(t.seconds for t in times):.1f} s; report: {Path(args.out) / 'report.html'}")
    return 0 if all(not s.audit_log_problems for s in report.packs) else 1


def _cmd_simulate(args: argparse.Namespace) -> int:
    result = simulate_to(Path(args.out), args.pack, args.seed, args.calls, load_policy())
    _print(_json(result))
    return 0


def _cmd_audit(args: argparse.Namespace) -> int:
    result = audit_run(
        Path(args.input),
        Path(args.out),
        workers=args.workers,
        policy_path=Path(args.policy) if args.policy else None,
        classifier=not args.no_classifier,
    )
    _print(_json(result))
    return 0


def _cmd_verify_log(args: argparse.Namespace) -> int:
    problems = verify_log(Path(args.out))
    for problem in problems:
        _print(problem)
    _print("audit log intact" if not problems else f"{len(problems)} problem(s)")
    return 0 if not problems else 1


def _cmd_eval(args: argparse.Namespace) -> int:
    report = evaluate(Path(args.labels), Path(args.summaries), replicates=args.replicates)
    write_eval(report, Path(args.out))
    for row in _eval_table(report):
        _print(row)
    _print(f"wrote {args.out}")
    return 0


def _cmd_bench(args: argparse.Namespace) -> int:
    config = BenchConfig(
        label=args.label,
        pack=args.pack,
        seed=args.seed,
        calls=args.calls,
        workers=args.workers,
        repeats=args.repeats,
    )
    report = run_bench(config, Path(args.cache), Path(args.cache) / "work")
    path = write_bench(report, Path(args.out))
    if report.manifest.git_dirty:
        _print("WARNING: uncommitted changes; this result does not describe a commit")
    _print(
        f"{config.calls} calls, {report.frames} frames, "
        f"{config.workers} worker(s), {config.repeats} repeat(s): "
        f"{report.calls_per_s.mean:.0f} calls/s, {report.frames_per_s.mean:.0f} frames/s; "
        f"agent-turn latency p50 {report.agent_turn_latency_p50_us.mean:.0f} us, "
        f"p99 {report.agent_turn_latency_p99_us.mean:.0f} us"
    )
    _print(f"wrote {path}")
    return 0


def _cmd_profile(args: argparse.Namespace) -> int:
    cache = Path(args.cache)
    manifest = build_manifest()  # before the run: HEAD may move while it runs
    text = run_profile(
        args.pack, args.seed, args.calls, cache_dir=cache, work_dir=cache / "profile-work", manifest=manifest
    )
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"profile-{short_sha(manifest)}.txt"
    path.write_text(text, encoding="utf-8", newline="\n")
    _print(f"wrote {path}")
    return 0


def _floats(text: str) -> list[float]:
    return [float(part) for part in text.split(",") if part.strip()]


def _cmd_classifier_cv(args: argparse.Namespace) -> int:
    policy_path = Path(args.policy) if args.policy else default_policy_path()
    policy = load_policy(policy_path)
    manifest = build_manifest()
    report = cross_validate(policy, _floats(args.cs), _floats(args.thresholds), folds=args.folds)
    run = CvRun(manifest=manifest, policy_file=policy_path.name, policy_digest=policy.digest, cv=report)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"classifier-cv-{short_sha(manifest)}.json"
    path.write_bytes(msgspec.json.format(msgspec.json.encode(run), indent=2) + b"\n")
    if manifest.git_dirty:
        _print("WARNING: uncommitted changes; this result does not describe a commit")
    _print(
        f"{report.folds}-fold, template lines held out ({report.lines} lines, {report.train_calls} dev calls)"
    )
    _print(f"  {'C':>6s} {'threshold':>9s}  {'prec':>6s} {'recall':>6s} {'F1':>6s}")
    for pt in report.points:
        _print(f"  {pt.c:>6g} {pt.threshold:>9g}  {_pct(pt.precision)} {_pct(pt.recall)} {_pct(pt.f1)}")
    _print(f"wrote {path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="yuguard", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="end to end: simulate, audit, verify, evaluate, report")
    run.add_argument("--out", default="out", help="output directory (default: out)")
    run.add_argument(
        "--calls", type=int, default=DEFAULT_RUN_CALLS, help="calls per blind/held-out pack (dev: a quarter)"
    )
    run.add_argument(
        "--packs", default="blind2,blind,dev", help="comma-separated template packs (also: heldout)"
    )
    run.add_argument("--seed", type=int, default=DEFAULT_SEED)
    run.add_argument("--workers", type=int, default=_default_workers())
    run.add_argument("--replicates", type=int, default=1000, help="bootstrap replicates for the CIs")
    run.add_argument("--no-classifier", action="store_true", help="lexicon only (ablation)")
    run.add_argument("--policy", default=None, help="policy YAML (default: policies/v4.yaml)")
    run.set_defaults(func=_cmd_run)

    simulate = sub.add_parser("simulate", help="write a simulated frames.jsonl + labels.jsonl")
    simulate.add_argument("--out", required=True, help="output directory")
    simulate.add_argument("--pack", choices=PACK_NAMES, default="dev")
    simulate.add_argument("--calls", type=int, default=1000)
    simulate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    simulate.set_defaults(func=_cmd_simulate)

    audit = sub.add_parser("audit", help="audit a JSONL file of frames (schema in README)")
    audit.add_argument("--in", dest="input", required=True, help="input JSONL, one frame per line")
    audit.add_argument("--out", default="out", help="output directory (default: out)")
    audit.add_argument("--workers", type=int, default=1, help="worker processes / shards (default: 1)")
    audit.add_argument("--policy", default=None, help="policy YAML (default: policies/v4.yaml)")
    audit.add_argument("--no-classifier", action="store_true", help="lexicon only (ablation)")
    audit.set_defaults(func=_cmd_audit)

    verify = sub.add_parser(
        "verify-log", help="re-hash every audit chain and check it against audit_heads.json"
    )
    verify.add_argument("--out", default="out", help="output directory of an audit run (default: out)")
    verify.set_defaults(func=_cmd_verify_log)

    ev = sub.add_parser("eval", help="score summaries.jsonl against labels.jsonl")
    ev.add_argument("--labels", required=True)
    ev.add_argument("--summaries", required=True)
    ev.add_argument("--out", default="eval.json")
    ev.add_argument("--replicates", type=int, default=1000)
    ev.set_defaults(func=_cmd_eval)

    _add_measure_commands(sub)
    return parser


def _add_measure_commands(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """bench, profile and classifier-cv: the commands whose output lands in docs/bench."""
    bench = sub.add_parser("bench", help="benchmark the audit -> docs/bench/<label>-<sha>.json")
    bench.add_argument("--label", required=True)
    bench.add_argument("--calls", type=int, default=100_000)
    bench.add_argument("--pack", choices=PACK_NAMES, default="dev")
    bench.add_argument("--seed", type=int, default=DEFAULT_SEED)
    bench.add_argument("--workers", type=int, default=_default_workers())
    bench.add_argument("--repeats", type=int, default=5)
    bench.add_argument("--cache", default="out/bench-cache", help="where the simulated input is kept")
    bench.add_argument("--out", default="docs/bench")
    bench.set_defaults(func=_cmd_bench)

    profile = sub.add_parser("profile", help="cProfile one shard -> docs/bench/profile-<sha>.txt")
    profile.add_argument("--calls", type=int, default=10_000)
    profile.add_argument("--pack", choices=PACK_NAMES, default="dev")
    profile.add_argument("--seed", type=int, default=DEFAULT_SEED)
    profile.add_argument("--cache", default="out/bench-cache")
    profile.add_argument("--out", default="docs/bench")
    profile.set_defaults(func=_cmd_profile)

    cv = sub.add_parser(
        "classifier-cv", help="dev-only classifier cross-validation -> docs/bench/classifier-cv-<sha>.json"
    )
    cv.add_argument("--policy", default=None, help="policy YAML (default: policies/v4.yaml)")
    cv.add_argument("--cs", default="0.3,1,3,10,30", help="comma-separated regularisation strengths C")
    cv.add_argument("--thresholds", default="0.2,0.3,0.4,0.5,0.6,0.7", help="comma-separated thresholds")
    cv.add_argument("--folds", type=int, default=5)
    cv.add_argument("--out", default="docs/bench")
    cv.set_defaults(func=_cmd_classifier_cv)


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    result: int = args.func(args)
    return result
