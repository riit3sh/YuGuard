"""Audit chain: intact chains verify; any edit, drop, reorder or insert is detected."""

from __future__ import annotations

import copy
from typing import Any

import msgspec
import pytest

from tests.factories import disclosed, run_call
from yuguard.core.audit import AuditChain, AuditKind, enc_hook, genesis, to_builtins, verify_chain
from yuguard.core.redaction import EMPTY_REDACTED, RawText, RedactedText


def _log() -> list[dict[str, Any]]:
    result = run_call(
        disclosed().customer("please stop calling").agent("special offer, guaranteed returns").end()
    )
    return [to_builtins(r) for r in result.audit]


def test_intact_chain_and_json_round_trip() -> None:
    log = _log()
    assert verify_chain(log) is None
    assert log[0]["prev_hash"] == genesis(log[0]["call_id"])
    decoded = [msgspec.json.decode(msgspec.json.encode(r)) for r in log]
    assert verify_chain(decoded) is None
    assert verify_chain([]) is None


def test_chains_are_deterministic() -> None:
    assert _log() == _log()


@pytest.mark.parametrize("field", ["text", "decision", "detail", "seq", "ts"])
def test_edit_is_detected(field: str) -> None:
    log = _log()
    bad = copy.deepcopy(log)
    bad[2][field] = "tampered" if isinstance(bad[2][field], str) else 999
    assert verify_chain(bad) == 2


def test_edit_inside_a_violation_is_detected() -> None:
    log = _log()
    idx = next(i for i, r in enumerate(log) if r["violations"])
    log[idx]["violations"][0]["evidence"] = "nothing to see"
    assert verify_chain(log) == idx


def test_drop_reorder_insert_are_detected() -> None:
    log = _log()
    assert verify_chain(log[:1] + log[2:]) == 1
    assert verify_chain([log[0], log[2], log[1], *log[3:]]) == 1
    assert verify_chain([*log[:2], copy.deepcopy(log[1]), *log[2:]]) == 2
    rehashed = copy.deepcopy(log)
    rehashed[1]["call_id"] = "other"
    assert verify_chain(rehashed) == 1
    assert verify_chain([{**log[0], "call_id": 7}]) == 0


def test_plain_str_is_refused_at_runtime() -> None:
    chain = AuditChain("c", "v1")
    plain: Any = "raw text that skipped the shield"
    ts = _log_ts()
    with pytest.raises(TypeError, match="RedactedText"):
        chain.append(seq=0, ts=ts, kind=AuditKind.TURN, text=plain)
    record = chain.append(seq=0, ts=ts, kind=AuditKind.TURN, text=EMPTY_REDACTED)
    assert isinstance(record.text, RedactedText)
    assert chain.head == record.hash


def _log_ts() -> Any:
    return run_call(disclosed().end()).audit[0].ts


def test_raw_text_cannot_be_encoded() -> None:
    with pytest.raises(NotImplementedError, match="RawText"):
        enc_hook(RawText("4111 1111 1111 1111"))
