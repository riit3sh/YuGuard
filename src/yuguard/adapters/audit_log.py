"""Audit log files: append-only JSONL writer, chain-heads manifest, and verification.

Layout of a run's output directory:
- ``audit/shard-KK-of-NN.jsonl``: the records of the calls a shard owned, in the order produced.
  Each call's records sit in one file, in chain order.
- ``audit_heads.json``: for every call, its chain length and head hash, sorted by call_id, plus
  a digest over all of them. Per-call chains do not depend on the shard count, so this file is
  byte-identical for any worker count (I8) and fingerprints the whole log.

``verify_log`` re-hashes every chain and compares it with the manifest, so an edited, dropped,
reordered or inserted record, a truncated chain tail, or a whole missing call is reported.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from pathlib import Path
from types import TracebackType
from typing import Any, Final, Self

import msgspec

from yuguard.core.audit import AuditRecord, enc_hook, verify_chain
from yuguard.core.redaction import RedactedText

HEADS_FILE: Final = "audit_heads.json"
AUDIT_DIR: Final = "audit"

_ENCODER: Final = msgspec.json.Encoder(enc_hook=enc_hook)


class ChainHead(msgspec.Struct, frozen=True, array_like=True):
    records: int
    head: str


class HeadsManifest(msgspec.Struct, frozen=True, kw_only=True):
    calls: dict[str, ChainHead]  # sorted by call_id
    digest: str  # sha256 of the canonical JSON of ``calls``


def check_record(record: object) -> AuditRecord:
    """Runtime re-check of the redaction boundary: only AuditRecords whose text fields are
    exactly RedactedText may be written (a plain str that slipped past mypy is refused)."""
    if type(record) is not AuditRecord:
        msg = "audit writer accepts only AuditRecord"
        raise TypeError(msg)
    if type(record.text) is not RedactedText or any(
        type(v.evidence) is not RedactedText for v in record.violations
    ):
        msg = "audit record text must be RedactedText"
        raise TypeError(msg)
    return record


class AuditWriter:
    """Appends records to one JSONL file (mode "ab": never rewrites what is there)."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = path.open("ab")
        self._buf = bytearray()
        self.written = 0

    def write(self, record: object) -> None:
        _ENCODER.encode_into(check_record(record), self._buf, -1)
        self._buf.extend(b"\n")
        self.written += 1
        if len(self._buf) >= 1 << 20:
            self.flush()

    def flush(self) -> None:
        self._fh.write(self._buf)
        self._buf.clear()
        self._fh.flush()

    def close(self) -> None:
        self.flush()
        self._fh.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.close()


def heads_manifest(heads: Mapping[str, tuple[int, str]]) -> HeadsManifest:
    calls = {cid: ChainHead(n, h) for cid, (n, h) in sorted(heads.items())}
    digest = hashlib.sha256(msgspec.json.encode(calls)).hexdigest()
    return HeadsManifest(calls=calls, digest=digest)


def write_heads(out_dir: Path, heads: Mapping[str, tuple[int, str]]) -> HeadsManifest:
    manifest = heads_manifest(heads)
    (out_dir / HEADS_FILE).write_bytes(msgspec.json.encode(manifest) + b"\n")
    return manifest


def audit_files(out_dir: Path) -> list[Path]:
    return sorted((out_dir / AUDIT_DIR).glob("shard-*.jsonl"))


def verify_log(out_dir: Path) -> list[str]:
    """Problems found in a run's audit log (empty list = intact). Messages name files, line
    numbers, call ids and record indexes only; never record text."""
    problems: list[str] = []
    try:
        manifest = msgspec.json.decode((out_dir / HEADS_FILE).read_bytes(), type=HeadsManifest)
    except (OSError, msgspec.DecodeError) as exc:
        return [f"{HEADS_FILE}: unreadable ({type(exc).__name__})"]
    if heads_manifest({c: (h.records, h.head) for c, h in manifest.calls.items()}).digest != manifest.digest:
        problems.append(f"{HEADS_FILE}: digest does not match its call list")

    chains: dict[str, list[dict[str, Any]]] = {}
    for path in audit_files(out_dir):
        with path.open("rb") as fh:
            for line_no, line in enumerate(fh, start=1):
                try:
                    rec = msgspec.json.decode(line)
                except msgspec.DecodeError:
                    problems.append(f"{path.name}:{line_no}: not JSON")
                    continue
                if not isinstance(rec, dict) or not isinstance(rec.get("call_id"), str):
                    problems.append(f"{path.name}:{line_no}: not an audit record")
                    continue
                chains.setdefault(rec["call_id"], []).append(rec)

    for call_id in sorted(chains.keys() | manifest.calls.keys()):
        records = chains.get(call_id, [])
        expected = manifest.calls.get(call_id)
        if expected is None:
            problems.append(f"call {call_id}: in the log but not in {HEADS_FILE}")
            continue
        if not records:
            problems.append(f"call {call_id}: in {HEADS_FILE} but has no records")
            continue
        bad = verify_chain(records)
        if bad is not None:
            problems.append(f"call {call_id}: chain broken at record {bad}")
        elif len(records) != expected.records or records[-1].get("hash") != expected.head:
            problems.append(
                f"call {call_id}: chain ends at {len(records)} records, expected {expected.records}"
            )
    return problems
