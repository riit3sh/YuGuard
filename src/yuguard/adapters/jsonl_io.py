"""JSONL input: one frame per line (wire schema_version 1, see README), decoded with msgspec.

``text`` is decoded straight into ``RawText`` (masked), so raw transcript text never exists as a
plain ``str`` outside the shield. A line that cannot be decoded is quarantined, never fatal.

A quarantine record holds only the line number, an error category and the schema path of the
error (``$.speaker``). It never holds the line or msgspec's message: those messages quote input
values (``Invalid enum value '4111111111111111'``), which may be PII.
"""

from __future__ import annotations

import enum
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Final

import msgspec

from yuguard.core.redaction import RawText
from yuguard.core.types import Frame

_PATH_RE: Final = re.compile(r" - at `(\$[A-Za-z0-9_.\[\]]{0,80})`$")


class QuarantineReason(enum.Enum):
    JSON = "json"  # not valid JSON (or not UTF-8)
    NO_CALL_ID = "no_call_id"  # valid JSON without a string call_id: cannot be routed to a call
    SCHEMA = "schema"  # routed, but not a valid frame


class Quarantined(msgspec.Struct, frozen=True, kw_only=True):
    line: int  # 1-based line number in the input file
    reason: QuarantineReason
    path: str  # schema location of the error, e.g. "$.ts"; "$" when unknown


class _Route(msgspec.Struct):
    call_id: str


def _dec_hook(tp: type, obj: object) -> object:
    if tp is RawText and isinstance(obj, str):
        return RawText(obj)
    # ValueError (not NotImplementedError) so msgspec reports it as a ValidationError.
    msg = "expected a string"
    raise ValueError(msg)


_FRAME_DECODER: Final = msgspec.json.Decoder(Frame, dec_hook=_dec_hook)
_ROUTE_DECODER: Final = msgspec.json.Decoder(_Route)


def _error_path(exc: msgspec.ValidationError) -> str:
    match = _PATH_RE.search(str(exc))
    return match.group(1) if match else "$"


def route(line: bytes, line_no: int) -> str | Quarantined:
    """The line's call_id (cheap partial decode), or why it cannot be routed."""
    try:
        return _ROUTE_DECODER.decode(line).call_id
    except msgspec.ValidationError:
        return Quarantined(line=line_no, reason=QuarantineReason.NO_CALL_ID, path="$.call_id")
    except msgspec.DecodeError:
        return Quarantined(line=line_no, reason=QuarantineReason.JSON, path="$")


def decode_frame(line: bytes, line_no: int) -> Frame | Quarantined:
    try:
        return _FRAME_DECODER.decode(line)
    except msgspec.ValidationError as exc:
        return Quarantined(line=line_no, reason=QuarantineReason.SCHEMA, path=_error_path(exc))
    except msgspec.DecodeError:
        return Quarantined(line=line_no, reason=QuarantineReason.JSON, path="$")


def read_lines(path: Path) -> Iterator[tuple[int, bytes]]:
    """Non-blank lines with their 1-based line numbers, as bytes (no decode here)."""
    with path.open("rb") as fh:
        for line_no, line in enumerate(fh, start=1):
            stripped = line.strip()
            if stripped:
                yield line_no, stripped
