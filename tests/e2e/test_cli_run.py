"""End to end: ``yuguard run`` and the simulate / eval / bench / profile commands."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from yuguard.adapters.cli import main
from yuguard.adapters.report import REPORT_HTML, REPORT_JSON


def test_run_writes_every_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "out"
    args = [
        "run",
        "--out",
        str(out),
        "--calls",
        "60",
        "--packs",
        "dev",
        "--workers",
        "2",
        "--replicates",
        "50",
    ]
    assert main(args) == 0
    printed = capsys.readouterr().out
    assert "[dev] 60 calls" in printed
    assert "audit log intact" in printed
    for name in ("manifest.json", REPORT_JSON, REPORT_HTML, "timings.json"):
        assert (out / name).is_file(), name
    for name in (
        "eval.json",
        "summaries.jsonl",
        "audit_heads.json",
        "quarantine.jsonl",
        "breaker_events.jsonl",
        "breaker.json",
        "input/labels.jsonl",
    ):
        assert (out / "dev" / name).is_file(), name
    assert "breaker v13: " in printed
    report = json.loads((out / REPORT_JSON).read_text(encoding="utf-8"))
    assert report["packs"][0]["eval"]["calls"] == 60
    html = (out / REPORT_HTML).read_text(encoding="utf-8")
    assert html.startswith("<!DOCTYPE html>")
    assert "<script" not in html
    assert "R04_GUARANTEED_RETURN" in html
    assert "Circuit breaker" in html
    assert {v["agent_version"] for v in report["packs"][0]["run"]["breaker"]["versions"]} == {"v13", "v14"}


def test_run_rejects_unknown_pack(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["run", "--out", str(tmp_path), "--packs", "dev,nope"]) == 2
    assert "unknown pack" in capsys.readouterr().out


def test_simulate_then_audit_then_eval(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sim = tmp_path / "sim"
    assert main(["simulate", "--out", str(sim), "--calls", "30", "--seed", "4"]) == 0
    assert main(["audit", "--in", str(sim / "frames.jsonl"), "--out", str(tmp_path / "a")]) == 0
    out = tmp_path / "eval.json"
    args = [
        "eval",
        "--labels",
        str(sim / "labels.jsonl"),
        "--summaries",
        str(tmp_path / "a" / "summaries.jsonl"),
    ]
    assert main([*args, "--out", str(out), "--replicates", "20"]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["calls"] == 30
    assert "ALL" in capsys.readouterr().out


def test_bench_and_profile_commands(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cache, docs = str(tmp_path / "cache"), str(tmp_path / "bench")
    bench = ["bench", "--label", "t", "--calls", "20", "--workers", "1", "--repeats", "1"]
    assert main([*bench, "--cache", cache, "--out", docs]) == 0
    assert main(["profile", "--calls", "20", "--cache", cache, "--out", docs]) == 0
    names = sorted(p.name.split("-")[0] for p in (tmp_path / "bench").iterdir())
    assert names == ["profile", "t"]
    assert "calls/s" in capsys.readouterr().out
