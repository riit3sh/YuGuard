"""Shared test builders. All thresholds come from the default policy (never hardcoded here)."""

from __future__ import annotations

import itertools
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from functools import cache

from yuguard.adapters.policy_files import load_policy
from yuguard.adapters.train import train_scorer
from yuguard.core.audit import AuditRecord
from yuguard.core.pii_shield import TurnShield, shield_text
from yuguard.core.policy import Policy
from yuguard.core.redaction import RawText
from yuguard.core.session import Pipeline, StepOutput
from yuguard.core.types import (
    Account,
    Action,
    ActionName,
    CallEnd,
    CallStart,
    CallSummary,
    CallType,
    Frame,
    GuardDecision,
    ShieldConfig,
    ShieldedTurn,
    Speaker,
    Utterance,
)


@cache
def policy() -> Policy:
    return load_policy()


@cache
def pipeline() -> Pipeline:
    """The default policy, lexicon only (no classifier fallback)."""
    return Pipeline(policy())


@cache
def classifier_pipeline() -> Pipeline:
    """The default policy with its classifier fallback, trained on dev as the guard trains it."""
    return Pipeline(policy(), train_scorer(policy()))


SHIELD_CONFIG: ShieldConfig = policy().shield

# 10:00 IST on a weekday: inside calling hours.
DAY_START = datetime(2026, 12, 4, 4, 30, tzinfo=UTC)
ACCOUNT = Account(outstanding=Decimal(45000), emi=Decimal(5000), min_due=Decimal(2500))
DISCLOSURE = "this call is being recorded and i am an ai assistant from the lender."


def shield(text: str, config: ShieldConfig = SHIELD_CONFIG) -> ShieldedTurn:
    return shield_text(RawText(text), config)


def shield_chunks(chunks: list[str], config: ShieldConfig = SHIELD_CONFIG) -> tuple[ShieldedTurn, list[str]]:
    """Feed chunks one by one; return the closed turn and every streamed emission (tail included)."""
    turn_shield = TurnShield(config)
    emitted = [str(turn_shield.feed(RawText(c))) for c in chunks]
    tail, turn = turn_shield.finish()
    return turn, [*emitted, str(tail)]


class CallBuilder:
    """Builds an in-order frame list for one call. Turns are numbered per call."""

    def __init__(
        self,
        call_id: str = "c1",
        *,
        ts: datetime = DAY_START,
        call_type: CallType = CallType.COLLECTIONS,
        account: Account | None = ACCOUNT,
        customer_tz: str | None = None,
        agent_version: str = "v13",
    ) -> None:
        self.call_id = call_id
        self._seq = itertools.count()
        self._turn = itertools.count()
        self._ts = ts
        self.frames: list[Frame] = [
            CallStart(
                call_id=call_id,
                seq=next(self._seq),
                ts=ts,
                agent_version=agent_version,
                call_type=call_type,
                customer_tz=customer_tz,
                account=account,
            )
        ]

    def _tick(self) -> datetime:
        self._ts += timedelta(seconds=5)
        return self._ts

    def say(self, speaker: Speaker, text: str, chunks: Sequence[str] | None = None) -> CallBuilder:
        turn = next(self._turn)
        pieces = list(chunks) if chunks is not None else [text]
        for i, piece in enumerate(pieces):
            self.frames.append(
                Utterance(
                    call_id=self.call_id,
                    seq=next(self._seq),
                    ts=self._tick(),
                    speaker=speaker,
                    turn=turn,
                    text=RawText(piece),
                    eot=i == len(pieces) - 1,
                )
            )
        return self

    def say_as(self, who: str, text: str, chunks: Sequence[str] | None = None) -> CallBuilder:
        return self.say(Speaker(who), text, chunks)

    def agent(self, text: str, chunks: Sequence[str] | None = None) -> CallBuilder:
        return self.say(Speaker.AGENT, text, chunks)

    def customer(self, text: str, chunks: Sequence[str] | None = None) -> CallBuilder:
        return self.say(Speaker.CUSTOMER, text, chunks)

    def action(self, name: ActionName) -> CallBuilder:
        self.frames.append(Action(call_id=self.call_id, seq=next(self._seq), ts=self._tick(), name=name))
        return self

    def end(self) -> list[Frame]:
        self.frames.append(CallEnd(call_id=self.call_id, seq=next(self._seq), ts=self._tick()))
        return self.frames


class CallResult:
    def __init__(self, outputs: list[StepOutput]) -> None:
        self.decisions: list[GuardDecision] = [d for o in outputs for d in o.decisions]
        self.audit: list[AuditRecord] = [r for o in outputs for r in o.audit]
        summaries = [o.summary for o in outputs if o.summary is not None]
        assert len(summaries) == 1
        self.summary: CallSummary = summaries[0]

    def rule_ids(self) -> list[str]:
        return [v.rule_id for v in self.summary.violations]

    def agent_decisions(self) -> list[GuardDecision]:
        return [d for d in self.decisions if d.speaker is Speaker.AGENT]


def run_call(frames: Iterable[Frame], pipe: Pipeline | None = None) -> CallResult:
    """Run one call's in-order frames through a fresh session."""
    it = iter(frames)
    start = next(it)
    assert isinstance(start, CallStart)
    session, first = (pipe or pipeline()).open_call(start)
    outputs = [first]
    for frame in it:
        assert not isinstance(frame, CallStart)
        outputs.append(session.process(frame))
    return CallResult(outputs)


def disclosed() -> CallBuilder:
    """A call whose first agent turn makes both required disclosures."""
    return CallBuilder().agent(DISCLOSURE)
