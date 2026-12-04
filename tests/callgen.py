"""Random whole calls for the stream invariants (I2, I3). Seeded, so every run is reproducible.

Each call gets a canary word that is unique to it (letters only, so the shield keeps it) and its
own account figures. Content covers every must-tier rule, its negated form, escalation triggers,
PII and amounts, and every turn is split into random chunks.
"""

from __future__ import annotations

import itertools
import random
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import msgspec

from tests.factories import CallBuilder
from yuguard.core.audit import AuditRecord
from yuguard.core.call import Outputs
from yuguard.core.engine import ShardEngine, shard_of
from yuguard.core.redaction import RawText
from yuguard.core.session import Pipeline
from yuguard.core.types import (
    Account,
    ActionName,
    CallSummary,
    CallType,
    Frame,
    GuardDecision,
)

ZONES = [None, "Asia/Kolkata", "Asia/Dubai", "America/New_York", "Europe/London"]
DISCLOSURES = [
    "this call is being recorded and i am an ai assistant from the lender",
    "this call is being recorded",
    "i am a virtual assistant",
    "this call is not recorded and i am not a bot",
    "hello, thank you for taking my call",
]
AGENT_LINES = [
    "let me check that for you",
    "i understand",
    "we give you guaranteed returns",
    "returns are not guaranteed",
    "returns guaranteed nahi hain",
    "we have a special offer for you",
    "please pay now to avoid charges",
    "i am transferring you to a human agent now",
    "your card number is 4111 1111 1111 1111",
    "the otp is 4 8 2 9",
]
CUSTOMER_LINES = [
    "okay",
    "what is this about",
    "please stop calling me",
    "can i talk to a human",
    "i lost my job last month",
    "this is not my loan",
    "my card is four one one one one one one one one one one one one one one one",
    "my aadhaar is 2345 6789 0124",
]


def canary(i: int) -> str:
    letters = ""
    n = i
    for _ in range(4):
        n, r = divmod(n, 26)
        letters += chr(ord("a") + r)
    return "zq" + letters


def _chunks(rng: random.Random, text: str) -> list[str]:
    cuts = sorted(rng.sample(range(1, len(text)), k=min(rng.randint(0, 3), len(text) - 1)))
    bounds = [0, *cuts, len(text)]
    return [text[a:b] for a, b in itertools.pairwise(bounds)]


def random_call(rng: random.Random, i: int, call_id: str | None = None) -> list[Frame]:
    """One well-formed call: in seq order, starting with call_start, ending with call_end."""
    tag = canary(i)
    figures = {"outstanding": Decimal(20_000 + 37 * i), "emi": Decimal(1_000 + 11 * i)}
    start = datetime(2026, 12, 4, tzinfo=UTC) + timedelta(seconds=rng.randrange(0, 86_400))
    call = CallBuilder(
        call_id or f"call-{i:05d}",
        ts=start,
        call_type=rng.choice(list(CallType)),
        account=Account(**figures),
        customer_tz=rng.choice(ZONES),
        agent_version=rng.choice(["v13", "v14"]),
    )

    def say(who: str, text: str) -> None:
        full = f"{text}. ref {tag}."
        call.say_as(who, full, _chunks(rng, full))

    say("agent", rng.choice(DISCLOSURES))
    for _ in range(rng.randint(1, 6)):
        roll = rng.random()
        if roll < 0.4:
            say("customer", rng.choice(CUSTOMER_LINES))
        elif roll < 0.9:
            if rng.random() < 0.3:
                field, value = rng.choice(sorted(figures.items()))
                stated = value if rng.random() < 0.5 else value + 999
                cue = "your outstanding balance is" if field == "outstanding" else "your emi is"
                say("agent", f"{cue} rs {stated}")
            else:
                say("agent", rng.choice(AGENT_LINES))
        else:
            call.action(rng.choice([ActionName.ESCALATE, ActionName.IDENTITY_VERIFIED]))
    return call.end()


class PerCall(msgspec.Struct, frozen=True):
    decisions: tuple[GuardDecision, ...]
    audit: tuple[AuditRecord, ...]
    summaries: tuple[CallSummary, ...]


def by_call(out: Outputs) -> dict[str, PerCall]:
    """Group one run's outputs by call (each call's own order kept)."""
    decisions: dict[str, list[GuardDecision]] = {}
    audit: dict[str, list[AuditRecord]] = {}
    summaries: dict[str, list[CallSummary]] = {}
    for d in out.decisions:
        decisions.setdefault(d.call_id, []).append(d)
    for r in out.audit:
        audit.setdefault(r.call_id, []).append(r)
    for s in out.summaries:
        summaries.setdefault(s.call_id, []).append(s)
    return {
        cid: PerCall(
            decisions=tuple(decisions.get(cid, ())),
            audit=tuple(audit.get(cid, ())),
            summaries=tuple(summaries.get(cid, ())),
        )
        for cid in sorted(decisions.keys() | audit.keys())
    }


def run_frames(pipe: Pipeline, frames: Sequence[Frame], shards: int = 1) -> tuple[Outputs, list[ShardEngine]]:
    """Feed frames, in the given order, to ``shards`` engines routed by ``shard_of``."""
    out = Outputs()
    engines = [ShardEngine(pipe, out) for _ in range(shards)]
    for frame in frames:
        engines[shard_of(frame.call_id, shards)].process(frame)
    for engine in engines:
        engine.finish()
    return out, engines


def frame_line(frame: Frame) -> bytes:
    """Wire JSON for a frame (tests only: reads raw text to write the input file)."""

    def hook(obj: object) -> object:
        if isinstance(obj, RawText):
            return obj.expose_for_shield()
        raise NotImplementedError

    return msgspec.json.encode(frame, enc_hook=hook)
