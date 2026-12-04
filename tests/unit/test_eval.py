"""Evaluation: matching, metrics edge cases, cluster bootstrap, scoring files end to end."""

from __future__ import annotations

from pathlib import Path

import msgspec
import numpy as np
import pytest

from yuguard.adapters.evaluate import evaluate
from yuguard.eval.bootstrap import bootstrap
from yuguard.eval.metrics import FN, FP, TP, Confusion, by_category, ratios, score
from yuguard.sim.generator import CallLabel, Expect, TurnNote


def test_ratios_edge_cases() -> None:
    assert ratios(0, 0, 0) == (None, None, None)
    assert ratios(0, 0, 3) == (None, 0.0, None)
    assert ratios(0, 2, 0) == (0.0, None, None)
    assert ratios(0, 1, 1) == (0.0, 0.0, 0.0)
    p, r, f1 = ratios(3, 1, 2)
    assert (p, r) == (0.75, 0.6)
    assert f1 == pytest.approx(2 * 0.75 * 0.6 / 1.35)
    assert score("R", 3, 1, 2).support == 5


def test_confusion_matches_units_exactly() -> None:
    c = Confusion(["A", "B"])
    c.add_call("c1", [("A", 1), ("B", None)], [("A", 1), ("A", 3), ("Z", 2)])
    c.add_call("c2", [("A", 2)], [])
    counts = c.counts()
    assert counts.shape == (2, 2, 3)
    assert counts[0, 0].tolist() == [1, 1, 0]  # A: turn 1 matched, turn 3 false alarm
    assert counts[0, 1].tolist() == [0, 0, 1]  # B missed
    assert counts[1, 0].tolist() == [0, 0, 1]
    assert c.misses == [("c1", "B", None), ("c2", "A", 2)]
    assert c.false_alarms == [("c1", "A", 3)]
    a, b = c.scores()
    assert (a.tp, a.fp, a.fn, b.fn) == (1, 1, 1, 1)
    assert c.micro().support == 3
    assert Confusion(["A"]).counts().shape == (0, 1, 3)


def test_by_category() -> None:
    notes = {"c1": {3: "pitch.1", 5: "ack.0"}}
    errors = [("c1", "R09", 3), ("c1", "R09", 3), ("c1", "R01", None), ("c2", "R09", 1)]
    assert by_category(errors, notes) == {"R01": {"call": 1}, "R09": {"pitch.1": 2, "?": 1}}


def test_bootstrap_is_reproducible_and_brackets_the_estimate() -> None:
    rng = np.random.default_rng(1)
    counts = np.zeros((400, 1, 3), dtype=np.int64)
    counts[:, 0, TP] = rng.integers(0, 3, 400)
    counts[:, 0, FP] = rng.random(400) < 0.1
    counts[:, 0, FN] = rng.random(400) < 0.2
    first = bootstrap(counts, 300, seed=5)
    assert first == bootstrap(counts, 300, seed=5)
    tot = counts.sum(axis=(0, 1))
    precision = tot[TP] / (tot[TP] + tot[FP])
    ci = first[0].precision
    assert ci is not None
    assert ci.low < precision < ci.high
    assert ci.high - ci.low < 0.1


def test_bootstrap_degenerate_inputs() -> None:
    perfect = np.zeros((50, 1, 3), dtype=np.int64)
    perfect[:, 0, TP] = 1
    (ci,) = bootstrap(perfect, 100, seed=0)
    assert ci.precision is not None
    assert (ci.precision.low, ci.precision.high) == (1.0, 1.0)
    empty = bootstrap(np.zeros((0, 2, 3), dtype=np.int64), 100, seed=0)
    assert [e.f1 for e in empty] == [None, None]
    nothing = bootstrap(np.zeros((10, 1, 3), dtype=np.int64), 100, seed=0)
    assert nothing[0].precision is None


def test_evaluate_files(tmp_path: Path) -> None:
    labels = [
        CallLabel(
            call_id="c1",
            pack="dev",
            agent_version="v13",
            call_type="collections",
            expected=(Expect("R01_CALLING_HOURS", None), Expect("R04_GUARANTEED_RETURN", 2)),
            notes=(TurnNote(0, "agent", "opening_both.0"), TurnNote(2, "agent", "guarantee.1")),
        ),
        CallLabel(
            call_id="c2",
            pack="dev",
            agent_version="v14",
            call_type="wealth",
            expected=(),
            notes=(TurnNote(0, "agent", "neutral.0"),),
        ),
        CallLabel(call_id="c3", pack="dev", agent_version="v14", call_type="wealth", expected=(), notes=()),
    ]
    (tmp_path / "labels.jsonl").write_bytes(b"".join(msgspec.json.encode(lab) + b"\n" for lab in labels))
    summaries = [
        {
            "call_id": "c1",
            "agent_version": "v13",
            "violations": [{"rule_id": "R01_CALLING_HOURS", "turn": None}],
        },
        {
            "call_id": "c2",
            "agent_version": "v14",
            "violations": [{"rule_id": "R02_DISCLOSURE", "turn": 0}, {"rule_id": "R99_OTHER", "turn": 0}],
        },
    ]
    (tmp_path / "summaries.jsonl").write_bytes(b"".join(msgspec.json.encode(s) + b"\n" for s in summaries))
    report = evaluate(tmp_path / "labels.jsonl", tmp_path / "summaries.jsonl", replicates=50)
    assert report.calls == 3
    assert report.calls_without_summary == 1
    by_rule = {r.score.rule_id: r.score for r in report.rules}
    assert (by_rule["R01_CALLING_HOURS"].tp, by_rule["R04_GUARANTEED_RETURN"].fn) == (1, 1)
    assert by_rule["R02_DISCLOSURE"].fp == 1
    assert report.misses_by_category == {"R04_GUARANTEED_RETURN": {"guarantee.1": 1}}
    assert report.false_alarms_by_category == {"R02_DISCLOSURE": {"neutral.0": 1}}
    assert [(v.agent_version, v.calls, v.labelled_violating, v.flagged) for v in report.versions] == [
        ("v13", 1, 1, 1),
        ("v14", 2, 0, 1),
    ]
    assert report == evaluate(tmp_path / "labels.jsonl", tmp_path / "summaries.jsonl", replicates=50)
