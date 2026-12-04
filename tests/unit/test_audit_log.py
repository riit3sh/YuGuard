"""Audit log files: writer boundary checks, heads manifest, and tamper detection by verify_log."""

from __future__ import annotations

import random
from pathlib import Path
from typing import cast

import msgspec
import pytest

from tests.callgen import random_call, run_frames
from tests.factories import pipeline, run_call
from yuguard.adapters.audit_log import (
    AUDIT_DIR,
    HEADS_FILE,
    AuditWriter,
    audit_files,
    check_record,
    heads_manifest,
    verify_log,
    write_heads,
)
from yuguard.core.audit import AuditRecord
from yuguard.core.redaction import RedactedText

SHARD_FILE = "shard-00-of-01.jsonl"


def write_run(out_dir: Path, n_calls: int = 3) -> None:
    rng = random.Random(5)
    frames = [f for i in range(n_calls) for f in random_call(rng, i)]
    out, engines = run_frames(pipeline(), frames)
    with AuditWriter(out_dir / AUDIT_DIR / SHARD_FILE) as writer:
        for record in out.audit:
            writer.write(record)
    write_heads(out_dir, engines[0].heads())


def lines(out_dir: Path) -> list[bytes]:
    return (out_dir / AUDIT_DIR / SHARD_FILE).read_bytes().splitlines(keepends=True)


def rewrite(out_dir: Path, new_lines: list[bytes]) -> None:
    (out_dir / AUDIT_DIR / SHARD_FILE).write_bytes(b"".join(new_lines))


def a_record() -> AuditRecord:
    return run_call(random_call(random.Random(1), 0)).audit[0]


def test_intact_log_verifies(tmp_path: Path) -> None:
    write_run(tmp_path)
    assert verify_log(tmp_path) == []
    assert [p.name for p in audit_files(tmp_path)] == [SHARD_FILE]


def test_writer_refuses_anything_but_redacted_records(tmp_path: Path) -> None:
    record = a_record()
    assert check_record(record) is record
    with pytest.raises(TypeError, match="AuditRecord"):
        check_record({"text": "4111111111111111"})
    forged = msgspec.structs.replace(record, text=cast(RedactedText, "4111111111111111"))
    with pytest.raises(TypeError, match="RedactedText"):
        check_record(forged)
    with AuditWriter(tmp_path / "a.jsonl") as writer, pytest.raises(TypeError):
        writer.write(forged)
    assert (tmp_path / "a.jsonl").read_bytes() == b""


def test_writer_appends_and_never_truncates(tmp_path: Path) -> None:
    path = tmp_path / "a.jsonl"
    for _ in range(2):
        with AuditWriter(path) as writer:
            writer.write(a_record())
    assert len(path.read_bytes().splitlines()) == 2


def test_heads_manifest_is_sorted_and_order_independent() -> None:
    a = heads_manifest({"b": (2, "x"), "a": (1, "y")})
    assert a == heads_manifest({"a": (1, "y"), "b": (2, "x")})
    assert list(a.calls) == ["a", "b"]


def test_edited_record_is_detected(tmp_path: Path) -> None:
    write_run(tmp_path)
    log = lines(tmp_path)
    edited = log[2].replace(b'"detail":"', b'"detail":"x', 1)
    assert edited != log[2]
    log[2] = edited
    rewrite(tmp_path, log)
    assert verify_log(tmp_path) == ["call call-00000: chain broken at record 2"]


def test_whitespace_only_change_is_not_a_tamper(tmp_path: Path) -> None:
    """Records are hashed in canonical form, so reformatting the JSON is not an edit."""
    write_run(tmp_path, n_calls=1)
    log = lines(tmp_path)
    log[1] = log[1].replace(b'"seq":', b'"seq": ', 1)
    rewrite(tmp_path, log)
    assert verify_log(tmp_path) == []


def test_dropped_tail_record_is_detected(tmp_path: Path) -> None:
    write_run(tmp_path, n_calls=1)
    n = len(lines(tmp_path))
    rewrite(tmp_path, lines(tmp_path)[:-1])
    assert verify_log(tmp_path) == [f"call call-00000: chain ends at {n - 1} records, expected {n}"]


def test_dropped_call_and_unlisted_call_are_detected(tmp_path: Path) -> None:
    write_run(tmp_path)
    rewrite(tmp_path, [line for line in lines(tmp_path) if b'"call_id":"call-00001"' not in line])
    assert verify_log(tmp_path) == [f"call call-00001: in {HEADS_FILE} but has no records"]

    heads = msgspec.json.decode((tmp_path / HEADS_FILE).read_bytes())
    del heads["calls"]["call-00002"]
    (tmp_path / HEADS_FILE).write_bytes(msgspec.json.encode(heads))
    assert verify_log(tmp_path) == [
        f"{HEADS_FILE}: digest does not match its call list",
        f"call call-00001: in {HEADS_FILE} but has no records",
        f"call call-00002: in the log but not in {HEADS_FILE}",
    ]


def test_garbage_lines_and_missing_manifest(tmp_path: Path) -> None:
    write_run(tmp_path, n_calls=1)
    n = len(lines(tmp_path))
    rewrite(tmp_path, [*lines(tmp_path), b"not json" + bytes([10]), b"[1, 2]" + bytes([10])])
    assert verify_log(tmp_path) == [
        f"{SHARD_FILE}:{n + 1}: not JSON",
        f"{SHARD_FILE}:{n + 2}: not an audit record",
    ]
    (tmp_path / HEADS_FILE).unlink()
    assert verify_log(tmp_path) == [f"{HEADS_FILE}: unreadable (FileNotFoundError)"]
