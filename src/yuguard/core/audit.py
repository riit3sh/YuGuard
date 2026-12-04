"""Hash-chained audit records (pure: building, sealing and verifying; adapters write the bytes).

Every call has its own chain, starting at ``genesis(call_id)``. Each record stores the previous
record's hash and its own hash = SHA-256(canonical JSON of the record without ``hash``). Editing,
dropping, reordering or inserting a record breaks the chain at that point. Per-call chains make
the log identical whatever the shard count (I8); a run-level manifest of chain heads (written by
``yuguard.adapters.audit_log``) catches a whole call, or a chain's tail, being dropped.

Text fields are ``RedactedText`` and are re-checked at runtime, so a plain ``str`` that slipped
past the type checker is still refused.
"""

from __future__ import annotations

import enum
import hashlib
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Final

import msgspec

from yuguard.core.redaction import RedactedText
from yuguard.core.types import Decision, Speaker, Violation

GENESIS_PREFIX: Final = b"yuguard-audit-v1\x00"


class AuditKind(enum.Enum):
    CALL_START = "call_start"
    TURN = "turn"
    ACTION = "action"
    CALL_END = "call_end"
    ANOMALY = "anomaly"


class AuditRecord(msgspec.Struct, frozen=True, kw_only=True):
    call_id: str
    index: int  # position in this call's chain, from 0
    seq: int  # frame seq that produced the record
    ts: datetime  # event time of that frame
    kind: AuditKind
    speaker: Speaker | None
    turn: int | None
    text: RedactedText
    decision: Decision | None
    violations: tuple[Violation, ...]
    detail: str
    policy_version: str
    prev_hash: str
    hash: str = ""


def enc_hook(obj: object) -> object:
    """msgspec cannot encode str subclasses; RedactedText is written as its plain string."""
    if isinstance(obj, RedactedText):
        return str.__str__(obj)
    msg = f"cannot encode {type(obj).__name__}"
    raise NotImplementedError(msg)


def genesis(call_id: str) -> str:
    return hashlib.sha256(GENESIS_PREFIX + call_id.encode("utf-8")).hexdigest()


def body_hash(body: Mapping[str, Any]) -> str:
    """Hash of a record's builtin form (``hash`` key excluded). Same bytes whether the body
    comes from a fresh record or from a decoded JSON line."""
    payload = {k: v for k, v in body.items() if k != "hash"}
    return hashlib.sha256(msgspec.json.encode(payload)).hexdigest()


def to_builtins(record: AuditRecord) -> dict[str, Any]:
    out = msgspec.to_builtins(record, enc_hook=enc_hook)
    assert isinstance(out, dict)  # noqa: S101 - a Struct always becomes a dict
    return out


class AuditChain:
    """Builds one call's chain. Owned by that call's session."""

    __slots__ = ("_call_id", "_head", "_index", "_policy_version")

    def __init__(self, call_id: str, policy_version: str) -> None:
        self._call_id = call_id
        self._policy_version = policy_version
        self._head = genesis(call_id)
        self._index = 0

    @property
    def head(self) -> str:
        return self._head

    @property
    def length(self) -> int:
        return self._index

    def append(
        self,
        *,
        seq: int,
        ts: datetime,
        kind: AuditKind,
        text: RedactedText,
        speaker: Speaker | None = None,
        turn: int | None = None,
        decision: Decision | None = None,
        violations: tuple[Violation, ...] = (),
        detail: str = "",
    ) -> AuditRecord:
        if type(text) is not RedactedText or any(type(v.evidence) is not RedactedText for v in violations):
            msg = "audit records accept only RedactedText"
            raise TypeError(msg)
        record = AuditRecord(
            call_id=self._call_id,
            index=self._index,
            seq=seq,
            ts=ts,
            kind=kind,
            speaker=speaker,
            turn=turn,
            text=text,
            decision=decision,
            violations=violations,
            detail=detail,
            policy_version=self._policy_version,
            prev_hash=self._head,
        )
        sealed = msgspec.structs.replace(record, hash=body_hash(to_builtins(record)))
        self._head = sealed.hash
        self._index += 1
        return sealed


def verify_chain(records: Sequence[Mapping[str, Any]]) -> int | None:
    """Check one call's records (builtin form, in log order). Returns the index of the first bad
    record, or None if the chain is intact. An empty sequence is intact."""
    if not records:
        return None
    call_id = records[0].get("call_id")
    if not isinstance(call_id, str):
        return 0
    prev = genesis(call_id)
    for i, rec in enumerate(records):
        if (
            rec.get("call_id") != call_id
            or rec.get("index") != i
            or rec.get("prev_hash") != prev
            or rec.get("hash") != body_hash(rec)
        ):
            return i
        prev = str(rec["hash"])
    return None
