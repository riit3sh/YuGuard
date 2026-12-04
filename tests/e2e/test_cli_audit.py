"""End to end: ``yuguard audit`` on a JSONL file, then ``yuguard verify-log``."""

from __future__ import annotations

import random
from pathlib import Path

import msgspec
import pytest

from tests.callgen import frame_line, random_call
from tests.factories import CallBuilder
from yuguard.adapters.audit_log import AUDIT_DIR, HEADS_FILE
from yuguard.adapters.cli import main
from yuguard.adapters.parallel import QUARANTINE_FILE, SUMMARIES_FILE, audit_run, run_shard
from yuguard.core.engine import shard_of

RAW_PII = (b"4111111111111111", b"234567890124")  # a valid card and a valid Aadhaar
BAD_LINES = [b"{not json", b'{"call_id": 5}', b'{"type":"utterance","call_id":"call-00003","seq":"x"}']


def write_input(path: Path, n_calls: int = 30) -> None:
    rng = random.Random(11)
    frames = [f for i in range(n_calls - 1) for f in random_call(rng, i)]
    pii = b" and ".join(RAW_PII).decode()
    frames += (
        CallBuilder(f"call-{n_calls - 1:05d}").customer(f"my card and aadhaar are {pii}").agent(pii).end()
    )
    rng.shuffle(frames)
    body = [frame_line(f) for f in frames]
    body[5:5] = [*BAD_LINES, b"   "]
    path.write_bytes(b"\n".join(body) + b"\n")


def outputs(out: Path) -> dict[str, bytes]:
    return {name: (out / name).read_bytes() for name in (SUMMARIES_FILE, QUARANTINE_FILE, HEADS_FILE)}


def test_audit_then_verify(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src = tmp_path / "frames.jsonl"
    write_input(src)
    assert main(["audit", "--in", str(src), "--out", str(tmp_path / "w1"), "--workers", "1"]) == 0
    assert main(["audit", "--in", str(src), "--out", str(tmp_path / "w2"), "--workers", "2"]) == 0
    printed = capsys.readouterr().out
    assert '"calls": 30' in printed
    assert '"quarantined": 3' in printed

    assert outputs(tmp_path / "w1") == outputs(tmp_path / "w2")
    quarantine = [
        msgspec.json.decode(line) for line in (tmp_path / "w1" / QUARANTINE_FILE).read_bytes().splitlines()
    ]
    assert [(q["line"], q["reason"], q["path"]) for q in quarantine] == [
        (6, "json", "$"),
        (7, "no_call_id", "$.call_id"),
        (8, "schema", "$.seq"),
    ]
    summaries = (tmp_path / "w1" / SUMMARIES_FILE).read_bytes().splitlines()
    assert [msgspec.json.decode(s)["call_id"] for s in summaries] == [f"call-{i:05d}" for i in range(30)]

    for path in (tmp_path / "w1").rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            assert not any(pii in data for pii in RAW_PII), path.name
    assert all(src.read_bytes().count(pii) == 2 for pii in RAW_PII)  # the input really holds them

    assert main(["verify-log", "--out", str(tmp_path / "w2")]) == 0
    assert "audit log intact" in capsys.readouterr().out


def test_verify_log_fails_on_a_tampered_log(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src = tmp_path / "frames.jsonl"
    write_input(src, n_calls=5)
    audit_run(src, tmp_path / "out", workers=1)
    shard = tmp_path / "out" / AUDIT_DIR / "shard-00-of-01.jsonl"
    log = shard.read_bytes().splitlines(keepends=True)
    shard.write_bytes(b"".join(log[:3] + log[4:]))
    assert main(["verify-log", "--out", str(tmp_path / "out")]) == 1
    assert "1 problem(s)" in capsys.readouterr().out


def test_rerun_replaces_previous_shard_files(tmp_path: Path) -> None:
    src = tmp_path / "frames.jsonl"
    write_input(src, n_calls=4)
    audit_run(src, tmp_path / "out", workers=2)
    audit_run(src, tmp_path / "out", workers=1)
    assert sorted(p.name for p in (tmp_path / "out" / AUDIT_DIR).iterdir()) == ["shard-00-of-01.jsonl"]
    with pytest.raises(ValueError, match="workers"):
        audit_run(src, tmp_path / "out", workers=0)


def test_a_shard_processes_only_the_calls_it_owns(tmp_path: Path) -> None:
    """Run shard 1 of 2 in this process (the pool runs it in a child process)."""
    src = tmp_path / "frames.jsonl"
    write_input(src, n_calls=12)
    result = run_shard(str(src), str(tmp_path / "out"), 1, 2, None)
    owned = {f"call-{i:05d}" for i in range(12) if shard_of(f"call-{i:05d}", 2) == 1}
    assert set(result.heads) == owned
    assert 0 < len(owned) < 12
    # Unroutable lines are shard 0's to report; the routable bad line is call-00003's owner's.
    assert result.quarantined == (1 if shard_of("call-00003", 2) == 1 else 0)
