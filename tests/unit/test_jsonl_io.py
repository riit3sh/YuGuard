"""JSONL input adapter: decoding, routing, quarantine without PII, and never crashing."""

from __future__ import annotations

from pathlib import Path

import msgspec
import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests.callgen import frame_line
from tests.factories import CallBuilder
from yuguard.adapters.jsonl_io import Quarantined, QuarantineReason, decode_frame, read_lines, route
from yuguard.core.redaction import RawText
from yuguard.core.types import CallStart, Utterance

CARD = "4111111111111111"
UTT = (
    '{"type":"utterance","call_id":"c","seq":1,"ts":"2026-12-04T10:00:00+05:30",'
    '"speaker":"agent","turn":0,"eot":true,'
)


def test_round_trip_of_every_frame_type() -> None:
    frames = CallBuilder().agent("hello there").customer("my card is " + CARD).end()
    for i, frame in enumerate(frames):
        decoded = decode_frame(frame_line(frame), i)
        assert decoded == frame
    start, original = decode_frame(frame_line(frames[0]), 0), frames[0]
    assert isinstance(start, CallStart)
    assert isinstance(original, CallStart)
    assert start.account == original.account


def test_text_is_decoded_as_raw_text() -> None:
    frame = decode_frame((UTT + f'"text":"card {CARD}"}}').encode(), 1)
    assert isinstance(frame, Utterance)
    assert isinstance(frame.text, RawText)
    assert CARD not in repr(frame)


@pytest.mark.parametrize(
    ("line", "reason", "path"),
    [
        (UTT + f'"text":{CARD}}}', QuarantineReason.SCHEMA, "$.text"),
        (UTT.replace('"agent"', f'"{CARD}"') + '"text":"x"}', QuarantineReason.SCHEMA, "$.speaker"),
        (UTT.replace("+05:30", "") + '"text":"x"}', QuarantineReason.SCHEMA, "$.ts"),
        (
            '{"type":"call_end","call_id":"c","seq":-1,"ts":"2026-12-04T10:00:00Z"}',
            QuarantineReason.SCHEMA,
            "$.seq",
        ),
        (f'{{"type":"x{CARD}","call_id":"c"}}', QuarantineReason.SCHEMA, "$.type"),
        ('{"call_id":"c","seq":1}', QuarantineReason.SCHEMA, "$"),
        (
            '{"type":"call_start","call_id":"c","seq":0,"ts":"2026-12-04T10:00:00Z","agent_version":"v",'
            f'"call_type":"wealth","account":{{"x{CARD}":1}}}}',
            QuarantineReason.SCHEMA,
            "$.account",
        ),
        (f"not json {CARD}", QuarantineReason.JSON, "$"),
    ],
)
def test_bad_lines_are_quarantined_without_their_content(
    line: str, reason: QuarantineReason, path: str
) -> None:
    result = decode_frame(line.encode(), 7)
    assert result == Quarantined(line=7, reason=reason, path=path)
    assert CARD not in msgspec.json.encode(result).decode()


def test_route() -> None:
    assert route(b'{"call_id":"abc","anything":1}', 1) == "abc"
    assert route(b'{"call_id":4111}', 2) == Quarantined(
        line=2, reason=QuarantineReason.NO_CALL_ID, path="$.call_id"
    )
    assert route(b"{1,", 3) == Quarantined(line=3, reason=QuarantineReason.JSON, path="$")
    # Not an object at all: msgspec rejects the type before reading on, so it cannot be routed.
    assert route(b"[1,", 3) == Quarantined(line=3, reason=QuarantineReason.NO_CALL_ID, path="$.call_id")
    assert route(b"\xff\xfe", 4) == Quarantined(line=4, reason=QuarantineReason.JSON, path="$")


def test_read_lines_skips_blank_lines(tmp_path: Path) -> None:
    src = tmp_path / "in.jsonl"
    src.write_bytes(b'{"a":1}\n\n   \r\n{"b":2}\r\n')
    assert list(read_lines(src)) == [(1, b'{"a":1}'), (4, b'{"b":2}')]


@given(st.binary(max_size=300) | st.text(max_size=300).map(str.encode))
def test_any_bytes_decode_or_quarantine_never_raise(data: bytes) -> None:
    assert isinstance(route(data, 1), str | Quarantined)
    result = decode_frame(data, 1)
    if isinstance(result, Quarantined):
        assert len(result.path) <= 82
        assert all(ch.isalnum() or ch in "$._[]" for ch in result.path)
