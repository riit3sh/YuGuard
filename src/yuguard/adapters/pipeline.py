"""``yuguard run``: simulate -> audit -> verify -> evaluate -> report, for each template pack.

Layout of ``out/``:
  manifest.json                     environment of the run (git sha, lockfile hash, machine)
  report.json, report.html          deterministic results (no timings)
  timings.json                      wall time of each stage (varies run to run)
  <pack>/input/frames.jsonl         the simulated input stream (synthetic raw PII on purpose)
  <pack>/input/labels.jsonl         ground truth per call (no PII)
  <pack>/audit/*.jsonl, audit_heads.json, summaries.jsonl, quarantine.jsonl, eval.json,
  <pack>/breaker_events.jsonl, breaker.json   circuit breaker state changes and per-version totals

Everything except ``<pack>/input/frames.jsonl`` is output and holds no raw PII (I1).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Final

import msgspec

from yuguard.adapters.audit_log import verify_log
from yuguard.adapters.classifier_eval import CALIBRATION_CALLS, evaluate_classifier
from yuguard.adapters.evaluate import EVAL_FILE, evaluate, write_eval
from yuguard.adapters.manifest import Manifest, build_manifest
from yuguard.adapters.parallel import SUMMARIES_FILE, audit_run
from yuguard.adapters.policy_files import load_policy
from yuguard.adapters.report import PackSection, Report, violation_examples, write_report
from yuguard.adapters.simulate import FRAMES_FILE, LABELS_FILE, simulate_to
from yuguard.adapters.train import train_scorer
from yuguard.core.scoring import IntentScorer

INPUT_DIR: Final = "input"
TIMINGS_FILE: Final = "timings.json"
MANIFEST_FILE: Final = "manifest.json"


class PackPlan(msgspec.Struct, frozen=True):
    pack: str
    calls: int


class StageTime(msgspec.Struct, frozen=True, array_like=True):
    stage: str
    seconds: float


class Timings(msgspec.Struct, frozen=True, kw_only=True):
    """The run's settings and stage durations: everything that may differ between equal runs."""

    workers: int
    seed: int
    stages: tuple[StageTime, ...]


def run_pipeline(
    out_dir: Path,
    plans: list[PackPlan],
    *,
    seed: int,
    workers: int,
    replicates: int = 1000,
    classifier: bool = True,
    say: Callable[[str], None] = lambda _: None,
    policy_path: Path | None = None,
) -> tuple[Report, Manifest, list[StageTime]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = build_manifest()
    (out_dir / MANIFEST_FILE).write_bytes(_pretty(manifest))
    policy = load_policy(policy_path)  # the default policy unless a file is given
    stages = _Stages(say)
    scorer: IntentScorer | None = None
    if classifier and policy.classifier is not None:
        scorer = stages.run("train classifier (dev calls)", lambda: train_scorer(policy))
    sections = [
        _run_pack(
            out_dir / plan.pack,
            plan,
            seed=seed,
            workers=workers,
            replicates=replicates,
            stages=stages,
            scorer=scorer,
            policy_path=policy_path,
        )
        for plan in plans
    ]
    report = Report(
        title="YuGuard run report",
        policy_version=policy.version,
        policy_digest=policy.digest,
        git_sha=manifest.git_sha,
        packs=tuple(sections),
    )
    stages.run("report", lambda: write_report(report, out_dir))
    timings = Timings(workers=workers, seed=seed, stages=tuple(stages.times))
    (out_dir / TIMINGS_FILE).write_bytes(_pretty(timings))
    return report, manifest, stages.times


class _Stages:
    """Runs pipeline stages, timing each one and announcing it."""

    def __init__(self, say: Callable[[str], None]) -> None:
        self.say = say
        self.times: list[StageTime] = []

    def run[T](self, stage: str, fn: Callable[[], T]) -> T:
        t0 = time.perf_counter()
        value = fn()
        took = time.perf_counter() - t0
        self.times.append(StageTime(stage, round(took, 3)))
        self.say(f"  {stage:<28s} {took:7.1f} s")
        return value


def _run_pack(
    where: Path,
    plan: PackPlan,
    *,
    seed: int,
    workers: int,
    replicates: int,
    stages: _Stages,
    scorer: IntentScorer | None,
    policy_path: Path | None,
) -> PackSection:
    stages.say(f"pack {plan.pack}: {plan.calls} calls, seed {seed}, {workers} worker(s)")
    name, inp = plan.pack, where / INPUT_DIR
    policy = load_policy(policy_path)
    sim = stages.run(f"{name}: simulate", lambda: simulate_to(inp, name, seed, plan.calls, policy))
    run = stages.run(
        f"{name}: audit",
        lambda: audit_run(
            inp / FRAMES_FILE, where, workers, policy_path, classifier=scorer is not None, scorer=scorer
        ),
    )
    problems = stages.run(f"{name}: verify audit log", lambda: verify_log(where))
    ev = stages.run(
        f"{name}: evaluate",
        lambda: evaluate(inp / LABELS_FILE, where / SUMMARIES_FILE, replicates=replicates),
    )
    write_eval(ev, where / EVAL_FILE)
    clf_eval = None
    if scorer is not None:
        n = min(plan.calls, CALIBRATION_CALLS)
        clf_eval = stages.run(
            f"{name}: classifier on its own", lambda: evaluate_classifier(name, policy, scorer, seed, n)
        )
    return PackSection(
        pack=name,
        sim=sim,
        run=run,
        audit_log_problems=tuple(problems),
        eval=ev,
        examples=violation_examples(where),
        classifier=clf_eval,
    )


def _pretty(obj: object) -> bytes:
    return msgspec.json.format(msgspec.json.encode(obj), indent=2) + b"\n"
