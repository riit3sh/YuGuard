"""Simulator: packs validate, calls are deterministic and well formed, labels follow the policy."""

from __future__ import annotations

import random
import re
from datetime import time
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import msgspec
import pytest
import yaml

from tests.factories import policy, shield
from yuguard.adapters.jsonl_io import Quarantined, decode_frame
from yuguard.adapters.policy_files import default_policy_path
from yuguard.core.checksums import luhn_ok, verhoeff_ok
from yuguard.core.policy import parse_policy
from yuguard.core.types import CallEnd, CallStart, Utterance
from yuguard.sim import spoken
from yuguard.sim.generator import (
    R01,
    R02,
    Oracle,
    SimCall,
    WireUtterance,
    make_call,
    start_of,
)
from yuguard.sim.pack import PACK_NAMES, PACKS_DIR, PackError, load_pack, parse_pack
from yuguard.sim.stream import StreamStats, stream_lines

DEV = load_pack("dev")
ORACLE = Oracle(policy())
ENCODER = msgspec.json.Encoder()


def _pack_data(name: str = "dev") -> dict[str, Any]:
    data = yaml.safe_load((PACKS_DIR / f"{name}.yaml").read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


@pytest.mark.parametrize("name", PACK_NAMES)
def test_every_pack_loads(name: str) -> None:
    pack = load_pack(name)
    assert pack.pack == name


def test_unknown_pack_is_refused() -> None:
    with pytest.raises(PackError, match="unknown pack"):
        load_pack("nope")


@pytest.mark.parametrize(
    ("path", "value", "fragment"),
    [
        (("agent", "neutral"), [], "no lines"),
        (("agent", "neutral"), [" padded"], "blank or padded"),
        (("agent", "balance", "emi"), ["your emi is due"], "without {amount}"),
        (("agent", "neutral"), ["say {amount}"], "unexpected placeholder"),
        (("agent", "pii_readout"), {"card": ["{pii}"]}, "exactly"),
        (("customer", "pii_share"), {"card": ["{pii}"]}, "exactly"),
        (("versions", "v13", "share"), 0.5, "sum to 1"),
        (("rates", "trigger"), 1.5, "out of"),
        (("stream", "shuffle_window"), 0, "shuffle_window"),
        (("zones",), [], "must not be empty"),
        (("rates", "typo_rate"), 0.1, "invalid pack"),
    ],
)
def test_pack_errors(path: tuple[str, ...], value: object, fragment: str) -> None:
    data = _pack_data()
    node: Any = data
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    with pytest.raises(PackError, match=re.escape(fragment)):
        parse_pack(yaml.safe_dump(data))


def test_unparseable_pack() -> None:
    with pytest.raises(PackError, match="invalid pack"):
        parse_pack("a: [")


def test_oracle_needs_the_labelled_rules_and_single_turn_windows() -> None:
    text = default_policy_path().read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="does not enable"):
        Oracle(
            parse_policy(
                text.replace(
                    "  - id: R11_AGENT_PII_UTTERANCE\n    tier: must",
                    "  - id: R11_AGENT_PII_UTTERANCE\n    enabled: false\n    tier: must",
                )
            )
        )
    with pytest.raises(ValueError, match="within_agent_turns"):
        Oracle(parse_policy(text.replace("within_agent_turns: 1", "within_agent_turns: 2")))


def test_calls_are_deterministic_and_distinct() -> None:
    a = make_call(DEV, ORACLE, 7, 3)
    assert ENCODER.encode(a) == ENCODER.encode(make_call(DEV, ORACLE, 7, 3))
    assert ENCODER.encode(a) != ENCODER.encode(make_call(DEV, ORACLE, 7, 4))
    assert ENCODER.encode(a) != ENCODER.encode(make_call(DEV, ORACLE, 8, 3))


@pytest.mark.parametrize("index", range(40))
def test_call_is_well_formed_wire_input(index: int) -> None:
    call = make_call(DEV, ORACLE, 11, index)
    frames = [decode_frame(ENCODER.encode(f), i) for i, f in enumerate(call.frames)]
    assert not any(isinstance(f, Quarantined) for f in frames)
    assert isinstance(frames[0], CallStart)
    assert isinstance(frames[-1], CallEnd)
    assert [f.seq for f in call.frames] == list(range(len(call.frames)))
    assert all(a.ts <= b.ts for a, b in zip(call.frames, call.frames[1:], strict=False))
    assert {getattr(f, "call_id", None) for f in frames} == {call.call_id}
    assert start_of(DEV, ORACLE, 11, index) == call.start == call.frames[0].ts
    # chunks of each turn join back to the turn; the last chunk carries eot
    turns: dict[int, list[WireUtterance]] = {}
    for f in call.frames:
        if isinstance(f, WireUtterance):
            turns.setdefault(f.turn, []).append(f)
    assert sorted(turns) == [n.turn for n in call.label.notes]
    for chunks in turns.values():
        assert [c.eot for c in chunks] == [False] * (len(chunks) - 1) + [True]
        assert "".join(c.text for c in chunks).strip()
    assert sum(isinstance(f, Utterance) for f in frames) == sum(len(t) for t in turns.values())


def test_r01_label_follows_the_policy_hours() -> None:
    start_h, end_h = ORACLE.hours
    seen = {True: 0, False: 0}
    for index in range(400):
        call = make_call(DEV, ORACLE, 5, index)
        head = call.frames[0]
        assert isinstance(head, msgspec.Struct)
        tz = ZoneInfo(getattr(head, "customer_tz", None) or policy().default_tz)
        local = call.start.astimezone(tz).time()
        outside = not start_h <= local < end_h
        expected = outside and call.label.call_type == "collections"
        assert any(e.rule_id == R01 for e in call.label.expected) == expected
        seen[expected] += 1
    assert seen[True] > 0
    assert seen[False] > 0


def test_r02_label_is_on_the_first_agent_turn() -> None:
    for index in range(200):
        label = make_call(DEV, ORACLE, 6, index).label
        first_agent = next(n.turn for n in label.notes if n.speaker == "agent")
        for e in label.expected:
            if e.rule_id == R02:
                assert e.turn == first_agent


def test_faulty_version_violates_more() -> None:
    rates: dict[str, list[int]] = {}
    for index in range(1500):
        label = make_call(DEV, ORACLE, 9, index).label
        row = rates.setdefault(label.agent_version, [0, 0])
        row[0] += 1
        row[1] += bool(label.expected)
    healthy, faulty = (r[1] / r[0] for r in (rates["v13"], rates["v14"]))
    assert faulty > 1.5 * healthy


def test_stream_delivers_every_frame_with_duplicates_and_bad_lines() -> None:
    stats = StreamStats()
    seen: list[bytes] = []
    calls: list[SimCall] = []
    lines = list(stream_lines(DEV, ORACLE, 3, 60, on_call=calls.append, stats=stats))
    for call in calls:
        seen.extend(ENCODER.encode(f) for f in call.frames)
    assert stats.calls == 60 == len(calls)
    assert stats.frames == len(seen)
    assert stats.lines == len(lines) == stats.frames + stats.duplicates + stats.malformed
    assert set(seen) <= set(lines)
    bad = [line for line in lines if line not in set(seen)]
    assert len(bad) == stats.malformed
    assert all(isinstance(decode_frame(b, 0), Quarantined) or b in seen for b in bad)
    assert lines == list(stream_lines(DEV, ORACLE, 3, 60))
    assert lines != [ENCODER.encode(f) for c in sorted(calls, key=lambda c: c.start) for f in c.frames]


def test_pii_values_are_valid() -> None:
    rng = random.Random(1)
    for _ in range(200):
        assert luhn_ok(spoken.card(rng))
        assert verhoeff_ok(spoken.aadhaar(rng))
        assert re.fullmatch(r"[A-Z]{5}[0-9]{4}[A-Z]", spoken.pan(rng))
        assert re.fullmatch(r"[6-9][0-9]{9}", spoken.phone(rng))


@pytest.mark.parametrize("style", DEV.amount_styles)
def test_dev_amount_styles_are_read_back_by_the_shield(style: str) -> None:
    rng = random.Random(style)
    for _ in range(30):
        n = rng.randrange(200, 900_000)
        turn = shield(f"your emi is {spoken.render_amount(random.Random(0), n, (style,))}")
        assert [q.value for q in turn.quantities] == [Decimal(n)], style


def test_number_words() -> None:
    assert spoken.indian_words(150_000) == "one lakh fifty thousand"
    assert (
        spoken.indian_words(12_345_678)
        == "one crore twenty three lakh forty five thousand six hundred seventy eight"
    )
    assert spoken.western_words(1_500_000) == "one million five hundred thousand"
    assert spoken.indian_words(0) == spoken.western_words(0) == "zero"
    assert spoken.indian_grouping(1_234_567) == "12,34,567"
    assert spoken.indian_grouping(999) == "999"
    rng = random.Random(4)
    for digits in ("000", "4111111111111111", "2345678901", "90090"):
        for _ in range(20):
            assert _read_spoken(spoken.spoken_digits(rng, digits)) == digits


def _read_spoken(text: str) -> str:
    words = {w: str(i) for i, w in enumerate(spoken.DIGIT_WORDS)} | {"oh": "0"}
    out, times = [], 1
    for word in text.split():
        if word in ("double", "triple"):
            times = 2 if word == "double" else 3
            continue
        out.append(words[word] * times)
        times = 1
    return "".join(out)


def test_start_time_boundaries_are_sampled() -> None:
    hits = set()
    for index in range(3000):
        call = make_call(DEV, ORACLE, 2, index)
        head = call.frames[0]
        tz = ZoneInfo(getattr(head, "customer_tz", None) or policy().default_tz)
        local = call.start.astimezone(tz).time()
        if local in (time(7, 59, 59), time(8, 0), time(18, 59, 59), time(19, 0)):
            hits.add(local)
    assert len(hits) >= 3


def test_simulated_input_round_trips_through_the_reader(tmp_path: Path) -> None:
    from yuguard.adapters.simulate import read_labels, simulate_to  # noqa: PLC0415

    result = simulate_to(tmp_path, "dev", 1, 25, policy())
    labels = read_labels(tmp_path / "labels.jsonl")
    assert [lab.call_id for lab in labels] == sorted(lab.call_id for lab in labels)
    assert result.calls == len(labels) == 25
    text = (tmp_path / "labels.jsonl").read_text(encoding="utf-8")
    assert "{pii}" not in text
