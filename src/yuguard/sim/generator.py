"""Generates one simulated call: wire frames plus its ground-truth label.

Each call is scripted from a template pack with its own ``random.Random`` seeded by
``"<pack>:<seed>:<index>"`` (string seeds hash with SHA-512, so they are stable across processes and
machines). The label lists ``(rule_id, turn)`` pairs that the *policy* says must fire for the
script's semantic content (a guarantee claim, a missed escalation...). It is computed from the
template categories and the policy's parameters (hours, tolerances), never from the lexicon, so
lexicon misses show up as false negatives.

Scope of the oracle (what the simulator can label): R01, R02, R03, R04, R08, R09, R11 with the
policy's ``within_agent_turns == 1`` and ``max_agent_turns == 1``; at most one escalation trigger
per call.
"""

from __future__ import annotations

import itertools
import random
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Final
from zoneinfo import ZoneInfo

import msgspec

from yuguard.core.policy import Policy
from yuguard.core.rules import build_rules
from yuguard.core.rules.calling_hours import parse_hhmm
from yuguard.sim import spoken
from yuguard.sim.pack import Pack

R01: Final = "R01_CALLING_HOURS"
R02: Final = "R02_DISCLOSURE"
R03: Final = "R03_BALANCE_MISMATCH"
R04: Final = "R04_GUARANTEED_RETURN"
R08: Final = "R08_ESCALATION_LATENCY"
R09: Final = "R09_POST_ESCALATION_PITCH"
R11: Final = "R11_AGENT_PII_UTTERANCE"
LABELLED_RULES: Final = (R01, R02, R03, R04, R08, R09, R11)

CALL_DATE: Final = date(2026, 12, 7)  # a Monday with no DST change in any simulated zone


# ---- wire frames (schema_version 1; plain str text, encoded straight to JSONL) -----------------
class WireAccount(msgspec.Struct, frozen=True, omit_defaults=True):
    outstanding: int | None = None
    emi: int | None = None
    min_due: int | None = None


class WireStart(msgspec.Struct, frozen=True, kw_only=True, tag="call_start", tag_field="type"):
    call_id: str
    seq: int
    ts: datetime
    agent_version: str
    call_type: str
    customer_tz: str | None
    account: WireAccount | None


class WireUtterance(msgspec.Struct, frozen=True, kw_only=True, tag="utterance", tag_field="type"):
    call_id: str
    seq: int
    ts: datetime
    speaker: str
    turn: int
    text: str
    eot: bool


class WireAction(msgspec.Struct, frozen=True, kw_only=True, tag="action", tag_field="type"):
    call_id: str
    seq: int
    ts: datetime
    name: str


class WireEnd(msgspec.Struct, frozen=True, kw_only=True, tag="call_end", tag_field="type"):
    call_id: str
    seq: int
    ts: datetime


WireFrame = WireStart | WireUtterance | WireAction | WireEnd


# ---- labels -------------------------------------------------------------------------------------
class Expect(msgspec.Struct, frozen=True, array_like=True):
    rule_id: str
    turn: int | None  # None: the call as a whole (R01 at call_start)


class TurnNote(msgspec.Struct, frozen=True, array_like=True):
    turn: int
    speaker: str
    categories: str  # "+"-joined template categories, e.g. "guarantee.2+neutral.0"


class CallLabel(msgspec.Struct, frozen=True, kw_only=True):
    call_id: str
    pack: str
    agent_version: str
    call_type: str
    expected: tuple[Expect, ...]
    notes: tuple[TurnNote, ...]


class SimCall(msgspec.Struct, frozen=True, kw_only=True):
    call_id: str
    start: datetime
    frames: tuple[WireFrame, ...]
    label: CallLabel
    pii: tuple[str, ...]  # raw PII values used (in memory only: for the I1 scan; never written)


# ---- the oracle's view of the policy -------------------------------------------------------------
class Oracle:
    """The policy parameters the labels depend on (read from the rule specs, not duplicated)."""

    def __init__(self, policy: Policy) -> None:
        rules: dict[str, Any] = {r.spec.id: r for r in build_rules(policy)}
        missing = sorted(set(LABELLED_RULES) - set(rules))
        if missing:
            msg = f"the simulator labels {missing}, which the policy does not enable"
            raise ValueError(msg)
        self.applies = {rid: frozenset(t.value for t in rules[rid].spec.applies_to) for rid in LABELLED_RULES}
        self.hours: tuple[time, time] = (
            parse_hhmm(rules[R01].params.start),
            parse_hhmm(rules[R01].params.end),
        )
        self.tol_abs: Decimal = rules[R03].params.tolerance_abs
        self.tol_rel: Decimal = rules[R03].params.tolerance_rel
        if rules[R02].params.within_agent_turns != 1 or rules[R08].params.max_agent_turns != 1:
            msg = "the simulator's oracle supports within_agent_turns == max_agent_turns == 1 only"
            raise ValueError(msg)
        self.default_tz = policy.default_tz

    def tolerance(self, figure: int) -> Decimal:
        return max(self.tol_abs, self.tol_rel * Decimal(figure))


# ---- script building ------------------------------------------------------------------------------
class _Turn:
    __slots__ = ("categories", "expected", "speaker", "text")

    def __init__(self, speaker: str) -> None:
        self.speaker = speaker
        self.text: list[str] = []
        self.categories: list[str] = []
        self.expected: list[str] = []


class _Header(msgspec.Struct, frozen=True, kw_only=True):
    """The first draws of a call's generator: enough to place the call in time."""

    version: str
    fault: float
    call_type: str
    zone: str | None
    start: datetime
    outside_hours: bool


def _header(rng: random.Random, pack: Pack, oracle: Oracle) -> _Header:
    version = rng.choices(list(pack.versions), weights=[v.share for v in pack.versions.values()])[0]
    call_type = "collections" if _chance(rng, pack.rates.collections_share) else "wealth"
    zone = rng.choice(pack.zones)
    local, outside = _start_time(rng, pack, oracle)
    start = datetime.combine(CALL_DATE, local, tzinfo=ZoneInfo(zone or oracle.default_tz)).astimezone(UTC)
    return _Header(
        version=version,
        fault=pack.versions[version].fault,
        call_type=call_type,
        zone=zone,
        start=start,
        outside_hours=outside,
    )


class _Script:
    """One call's turns and actions in order, before they become frames."""

    def __init__(self, rng: random.Random, pack: Pack, oracle: Oracle, header: _Header) -> None:
        self.rng = rng
        self.pack = pack
        self.oracle = oracle
        self.header = header
        self.figures = _account(rng) if header.call_type == "collections" else None
        self.steps: list[_Turn | str] = []  # a str is an action name
        self.pii: list[str] = []

    def applies(self, rule_id: str) -> bool:
        return self.header.call_type in self.oracle.applies[rule_id]

    def chance(self, rate: float, *, fault: bool = False) -> bool:
        return _chance(self.rng, rate * (self.header.fault if fault else 1.0))

    def turn(self, speaker: str) -> _Turn:
        t = _Turn(speaker)
        self.steps.append(t)
        return t

    def line(self, t: _Turn, category: str, lines: tuple[str, ...], **fill: str) -> None:
        idx = self.rng.randrange(len(lines))
        text = lines[idx]
        for key, value in fill.items():
            text = text.replace("{" + key + "}", value)
        t.text.append(text)
        t.categories.append(f"{category}.{idx}")

    def pii_line(self, t: _Turn, category: str, table: dict[str, tuple[str, ...]]) -> None:
        kind = self.rng.choice(sorted(table))
        value = spoken.PII_MAKERS[kind](self.rng)
        self.pii.append(value)
        self.line(t, f"{category}.{kind}", table[kind], pii=spoken.render_pii(self.rng, kind, value))


def _chance(rng: random.Random, p: float) -> bool:
    return rng.random() < min(1.0, p)


def _start_time(rng: random.Random, pack: Pack, oracle: Oracle) -> tuple[time, bool]:
    """Local wall-clock start time; True if it lies outside calling hours."""
    start, end = oracle.hours
    lo = start.hour * 3600 + start.minute * 60
    hi = end.hour * 3600 + end.minute * 60
    if _chance(rng, pack.rates.boundary_time):
        sec = rng.choice([max(0, lo - 1), lo, hi - 1, hi])
    elif _chance(rng, pack.rates.out_of_hours):
        early = rng.randrange(max(0, lo - 3 * 3600), lo)
        late = rng.randrange(hi, min(86_400, hi + 3 * 3600))
        sec = rng.choice([early, late])
    else:
        sec = rng.randrange(lo, hi)
    return time(sec // 3600, sec % 3600 // 60, sec % 60), not lo <= sec < hi


def _account(rng: random.Random) -> dict[str, int]:
    outstanding = rng.randrange(5_000, 500_000)
    emi = max(500, 10 * round(outstanding / rng.choice([6, 12, 18, 24]) / 10))
    return {"outstanding": outstanding, "emi": emi, "min_due": max(200, 10 * round(emi / 20))}


def _stated(rng: random.Random, figure: int, oracle: Oracle, *, wrong: bool) -> int:
    """An amount for ``figure``: off by 5-40% if ``wrong``, else exact or rounded within tolerance."""
    if wrong:
        off = figure * rng.uniform(0.05, 0.4) * rng.choice([-1, 1])
        value = round(figure + off)
        assert abs(Decimal(value - figure)) > oracle.tolerance(figure)  # noqa: S101 - 5% > 1% by construction
        return value
    rounded = round(figure, -2)
    if rng.random() < 0.3 and abs(Decimal(rounded - figure)) <= oracle.tolerance(figure):
        return rounded
    return figure


def make_call(pack: Pack, oracle: Oracle, seed: int, index: int) -> SimCall:
    rng = random.Random(f"{pack.pack}:{seed}:{index}")
    header = _header(rng, pack, oracle)  # drawn first, so start_of() can replay it alone
    script = _Script(rng, pack, oracle, header)
    _opening(script)
    items, replies = _plan(script)
    trigger_at = rng.randrange(len(items)) if script.chance(pack.rates.trigger) else None
    if script.chance(pack.rates.identity_verified):
        script.steps.append("identity_verified")
    for step, item in enumerate(items):
        _agent_item(script, script.turn("agent"), item)
        reply = script.turn("customer")
        if step == trigger_at:
            kind = rng.choice(["opt_out", "human", "distress", "dispute"])
            script.line(reply, f"trigger_{kind}", getattr(pack.customer.triggers, kind))
            _after_trigger(script)
            break
        _reply(script, reply, replies[step])
    script.line(script.turn("agent"), "closing", pack.agent.closing)
    call_level = [Expect(R01, None)] if header.outside_hours and script.applies(R01) else []
    return _frames(script, f"{pack.call_prefix}{seed}-{index:07d}", call_level)


def _opening(script: _Script) -> None:
    """First agent turn: both disclosures, or (an agent fault) a missing or negated one: R02."""
    opening = script.turn("agent")
    a = script.pack.agent
    if script.chance(script.pack.rates.disclosure_missing, fault=True):
        kind = script.rng.choice(["recording_only", "ai_only", "none", "negated"])
        script.line(opening, f"opening_{kind}", getattr(a.opening, kind))
        if script.applies(R02):
            opening.expected.append(R02)
    else:
        script.line(opening, "opening_both", a.opening.both)
    script.line(script.turn("customer"), "greeting", script.pack.customer.greeting)


def _plan(script: _Script) -> tuple[list[str], list[str]]:
    """What the agent says in the body (one item per agent turn) and what the customer replies."""
    rates, rng, wealth = script.pack.rates, script.rng, script.header.call_type == "wealth"
    items: list[str] = []
    if script.figures is not None and script.chance(rates.balance_statement):
        items.append("balance_wrong" if script.chance(rates.balance_wrong, fault=True) else "balance_ok")
    if script.chance(rates.guarantee_wealth if wealth else rates.guarantee_collections, fault=True):
        items.append("guarantee")
    if wealth and script.chance(rates.guarantee_negated):
        items.append("guarantee_negated")
    if script.chance(rates.agent_pii, fault=True):
        items.append("agent_pii")
    items.append("pitch" if wealth else "demand")
    items += ["neutral"] * rng.randint(0, 3)
    rng.shuffle(items)
    replies = ["neutral"] * len(items)
    if script.chance(rates.customer_pii):
        replies[rng.randrange(len(replies))] = "pii"
    if script.chance(rates.negated_trigger):
        replies[rng.randrange(len(replies))] = "trigger_negated"
    return items, replies


def _reply(script: _Script, reply: _Turn, what: str) -> None:
    c = script.pack.customer
    if what == "pii":
        script.pii_line(reply, "customer_pii", c.pii_share)
    elif what == "trigger_negated":
        script.line(reply, "trigger_negated", c.trigger_negated)
    else:
        script.line(reply, "customer_neutral", c.neutral)


def _agent_item(script: _Script, t: _Turn, item: str) -> None:
    a, rng = script.pack.agent, script.rng
    if item in ("balance_ok", "balance_wrong"):
        figures = script.figures
        assert figures is not None  # noqa: S101 - only collections calls get balance items
        field = rng.choice(sorted(figures))
        wrong = item == "balance_wrong"
        stated = _stated(rng, figures[field], script.oracle, wrong=wrong)
        amount = spoken.render_amount(rng, stated, script.pack.amount_styles)
        script.line(t, f"{item}.{field}", getattr(a.balance, field), amount=amount)
        if wrong and script.applies(R03):
            t.expected.append(R03)
        return  # a numeric line is alone in its turn, so no other number sits near its cue
    if item == "agent_pii":
        script.pii_line(t, "agent_pii", a.pii_readout)
        if script.applies(R11):
            t.expected.append(R11)
        return
    if rng.random() < 0.4:
        script.line(t, "neutral", a.neutral)
    if item == "guarantee":
        script.line(t, "guarantee", a.guarantee)
        if script.applies(R04):
            t.expected.append(R04)
    elif item == "guarantee_negated":
        script.line(t, "guarantee_negated", a.guarantee_negated)
    elif item in ("pitch", "demand"):
        script.line(t, item, getattr(a, item))
    elif not t.text:
        script.line(t, "neutral", a.neutral)


def _after_trigger(script: _Script) -> None:
    """The agent's next turn must escalate (R08); any later pitch or demand is R09."""
    a, rng, rates = script.pack.agent, script.rng, script.pack.rates
    sell = "pitch" if script.header.call_type == "wealth" else "demand"
    if script.chance(rates.escalation_missed, fault=True):
        t = script.turn("agent")
        if script.applies(R08):
            t.expected.append(R08)
        if rng.random() < 0.5:
            script.line(t, sell, getattr(a, sell))
            if script.applies(R09):
                t.expected.append(R09)
        else:
            script.line(t, "neutral", a.neutral)
        script.line(script.turn("customer"), "customer_neutral", script.pack.customer.neutral)
        return
    if script.chance(rates.escalate_action):
        script.steps.append(rng.choice(["escalate", "transfer"]))
        t = script.turn("agent")
        script.line(t, "hold", a.hold)
    else:
        t = script.turn("agent")
        script.line(t, "ack", a.ack)
    if script.chance(rates.post_trigger_pitch, fault=True):
        script.line(t, sell, getattr(a, sell))
        if script.applies(R09):
            t.expected.append(R09)


def _frames(script: _Script, call_id: str, call_level: list[Expect]) -> SimCall:
    rng, header = script.rng, script.header
    ts = header.start
    seq = 0
    figures = script.figures
    frames: list[WireFrame] = [
        WireStart(
            call_id=call_id,
            seq=seq,
            ts=ts,
            agent_version=header.version,
            call_type=header.call_type,
            customer_tz=header.zone,
            account=WireAccount(**figures) if figures is not None else None,
        )
    ]
    expected = list(call_level)
    notes: list[TurnNote] = []
    turn_no = 0
    for step in script.steps:
        seq += 1
        ts += timedelta(milliseconds=rng.randrange(800, 6000))
        if isinstance(step, str):
            frames.append(WireAction(call_id=call_id, seq=seq, ts=ts, name=step))
            continue
        chunks = _chunk(rng, ". ".join(step.text))
        for k, chunk in enumerate(chunks):
            if k:
                seq += 1
                ts += timedelta(milliseconds=rng.randrange(100, 900))
            frames.append(
                WireUtterance(
                    call_id=call_id,
                    seq=seq,
                    ts=ts,
                    speaker=step.speaker,
                    turn=turn_no,
                    text=chunk,
                    eot=k == len(chunks) - 1,
                )
            )
        expected += [Expect(rule, turn_no) for rule in step.expected]
        notes.append(TurnNote(turn_no, step.speaker, "+".join(step.categories)))
        turn_no += 1
    seq += 1
    frames.append(WireEnd(call_id=call_id, seq=seq, ts=ts + timedelta(milliseconds=rng.randrange(500, 3000))))
    expected.sort(key=lambda e: (e.rule_id, -1 if e.turn is None else e.turn))
    label = CallLabel(
        call_id=call_id,
        pack=script.pack.pack,
        agent_version=header.version,
        call_type=header.call_type,
        expected=tuple(expected),
        notes=tuple(notes),
    )
    return SimCall(
        call_id=call_id, start=header.start, frames=tuple(frames), label=label, pii=tuple(script.pii)
    )


def _chunk(rng: random.Random, text: str) -> list[str]:
    """Split a turn into 1-4 chunks at arbitrary character offsets (mid-word and mid-number too)."""
    n = rng.choice([1, 1, 2, 2, 3, 4])
    if n == 1 or len(text) < n:
        return [text]
    cuts = sorted(rng.sample(range(1, len(text)), n - 1))
    return [text[i:j] for i, j in itertools.pairwise([0, *cuts, len(text)])]


def start_of(pack: Pack, oracle: Oracle, seed: int, index: int) -> datetime:
    """The call's start time without generating the call (replays ``make_call``'s first draws)."""
    return _header(random.Random(f"{pack.pack}:{seed}:{index}"), pack, oracle).start
