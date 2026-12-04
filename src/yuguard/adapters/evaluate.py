"""Scores an audit run against simulator labels: ``summaries.jsonl`` + ``labels.jsonl`` -> ``eval.json``.

The output holds only counts, rates, rule ids, call ids, turn numbers and template category
names, so it is deterministic for a given input and carries no text at all.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

import msgspec
import numpy as np

from yuguard.adapters.simulate import read_labels
from yuguard.eval.bootstrap import RuleIntervals, bootstrap
from yuguard.eval.metrics import Confusion, RuleScore, Unit, by_category
from yuguard.sim.generator import LABELLED_RULES

EVAL_FILE: Final = "eval.json"
_EXAMPLES: Final = 20  # error examples kept per kind (call id, rule, turn)


class _Violation(msgspec.Struct):
    rule_id: str
    turn: int | None


class _Summary(msgspec.Struct):
    call_id: str
    agent_version: str
    violations: list[_Violation]


class ScoredRule(msgspec.Struct, frozen=True, kw_only=True):
    score: RuleScore
    ci95: RuleIntervals


class VersionRate(msgspec.Struct, frozen=True, kw_only=True):
    agent_version: str
    calls: int
    labelled_violating: int  # calls with at least one labelled violation
    flagged: int  # calls the guard flagged with at least one (labelled) rule


class EvalReport(msgspec.Struct, frozen=True, kw_only=True):
    pack: str
    calls: int
    calls_without_summary: int
    unit: str
    bootstrap_replicates: int
    bootstrap_seed: int
    rules: tuple[ScoredRule, ...]
    micro: ScoredRule
    versions: tuple[VersionRate, ...]
    misses_by_category: dict[str, dict[str, int]]
    false_alarms_by_category: dict[str, dict[str, int]]
    miss_examples: tuple[tuple[str, str, int | None], ...]
    false_alarm_examples: tuple[tuple[str, str, int | None], ...]


def read_predictions(path: Path) -> dict[str, _Summary]:
    decoder = msgspec.json.Decoder(_Summary)
    with path.open("rb") as fh:
        rows = [decoder.decode(line) for line in fh if line.strip()]
    return {s.call_id: s for s in rows}


def evaluate(labels_path: Path, summaries_path: Path, replicates: int = 1000, seed: int = 0) -> EvalReport:
    labels = read_labels(labels_path)
    predicted = read_predictions(summaries_path)
    confusion = Confusion(LABELLED_RULES)
    versions: dict[str, list[int]] = {}
    missing = 0
    for label in labels:
        summary = predicted.get(label.call_id)
        if summary is None:
            missing += 1
        expected: set[Unit] = {(e.rule_id, e.turn) for e in label.expected}
        found: set[Unit] = {(v.rule_id, v.turn) for v in summary.violations} if summary else set()
        found = {u for u in found if u[0] in LABELLED_RULES}
        confusion.add_call(label.call_id, expected, found)
        row = versions.setdefault(label.agent_version, [0, 0, 0])
        row[0] += 1
        row[1] += bool(expected)
        row[2] += bool(found)
    counts = confusion.counts()
    with_total = np.concatenate([counts, counts.sum(axis=1, keepdims=True)], axis=1)
    intervals = bootstrap(with_total, replicates, seed)
    scores = confusion.scores()
    notes = {lab.call_id: {n.turn: n.categories for n in lab.notes} for lab in labels}
    return EvalReport(
        pack=labels[0].pack if labels else "",
        calls=len(labels),
        calls_without_summary=missing,
        unit="(call_id, rule_id, turn); turn is null for call-level rules",
        bootstrap_replicates=replicates,
        bootstrap_seed=seed,
        rules=tuple(ScoredRule(score=s, ci95=ci) for s, ci in zip(scores, intervals, strict=False)),
        micro=ScoredRule(score=confusion.micro(), ci95=intervals[-1]),
        versions=tuple(
            VersionRate(agent_version=v, calls=r[0], labelled_violating=r[1], flagged=r[2])
            for v, r in sorted(versions.items())
        ),
        misses_by_category=by_category(confusion.misses, notes),
        false_alarms_by_category=by_category(confusion.false_alarms, notes),
        miss_examples=tuple(confusion.misses[:_EXAMPLES]),
        false_alarm_examples=tuple(confusion.false_alarms[:_EXAMPLES]),
    )


def write_eval(report: EvalReport, path: Path) -> None:
    path.write_bytes(msgspec.json.format(msgspec.json.encode(report), indent=2) + b"\n")
