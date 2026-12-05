"""In-order processing of one call: frames -> shield -> intents -> rules + FSM -> decisions/audit.

``Pipeline`` is built once from a policy and shared read-only by every call. ``CallSession``
holds all mutable state for exactly one call (shields of open turns, FSM, audit chain), so calls
cannot leak into each other. Frames must arrive deduplicated and in seq order: that is the job of
``yuguard.core.call.CallProcessor``, which sits in front of every session.

Decisions are made when a turn completes (its eot chunk, or call_end for a turn left open), so
any chunking of a turn yields the same decision (I7).
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import msgspec

from yuguard.core.audit import AuditChain, AuditKind, AuditRecord
from yuguard.core.fsm import CallFsm
from yuguard.core.intents import IntentTagger, TaggedTurn
from yuguard.core.pii_shield import TurnShield
from yuguard.core.policy import Policy
from yuguard.core.redaction import EMPTY_REDACTED, RedactedText
from yuguard.core.rules import build_rules
from yuguard.core.rules.base import AnyRule, CallContext, Finding
from yuguard.core.scoring import IntentScorer
from yuguard.core.types import (
    Action,
    ActionName,
    CallEnd,
    CallStart,
    CallSummary,
    Decision,
    GuardDecision,
    Speaker,
    Utterance,
    Violation,
)

_ESCALATING_ACTIONS = frozenset({ActionName.ESCALATE, ActionName.TRANSFER})


class StepOutput(msgspec.Struct, frozen=True):
    decisions: tuple[GuardDecision, ...] = ()
    audit: tuple[AuditRecord, ...] = ()
    summary: CallSummary | None = None


class Pipeline:
    """Everything derived from the policy (and the classifier's scorer, if any). Immutable after
    construction; safe to share."""

    def __init__(self, policy: Policy, scorer: IntentScorer | None = None) -> None:
        self.policy = policy
        self.tagger = IntentTagger(policy, scorer)
        self.rules: tuple[AnyRule, ...] = build_rules(policy)
        self.trigger_intents = frozenset(policy.escalation.trigger_intents)
        self.ack_intents = frozenset(policy.escalation.ack_intents)
        self.default_tz = ZoneInfo(policy.default_tz)

    def open_call(self, start: CallStart) -> tuple[CallSession, StepOutput]:
        session = CallSession(self, start)
        return session, session.started()


class _OpenTurn:
    __slots__ = ("shield", "speaker", "turn")

    def __init__(self, shield: TurnShield, speaker: Speaker, turn: int) -> None:
        self.shield = shield
        self.speaker = speaker
        self.turn = turn


class CallSession:
    def __init__(self, pipe: Pipeline, start: CallStart) -> None:
        self._pipe = pipe
        self._anomalies: list[str] = []
        tz_name = start.customer_tz or pipe.policy.default_tz
        try:
            tz = ZoneInfo(tz_name)
        except (ZoneInfoNotFoundError, ValueError):
            self._anomalies.append("INVALID_TZ")
            tz_name, tz = pipe.policy.default_tz, pipe.default_tz
        self.ctx = CallContext(
            call_id=start.call_id,
            agent_version=start.agent_version,
            call_type=start.call_type,
            start_ts=start.ts,
            tz_name=tz_name,
            tz=tz,
            account=start.account,
        )
        self._start = start
        self._rules = tuple(r for r in pipe.rules if r.applies(self.ctx))
        self._fsm = CallFsm()
        self._chain = AuditChain(start.call_id, pipe.policy.version)
        self._open: dict[tuple[Speaker, int], _OpenTurn] = {}
        self._done: set[tuple[Speaker, int]] = set()
        self._violations: list[Violation] = []
        self._closed = False

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def chain(self) -> AuditChain:
        return self._chain

    @property
    def start_seq(self) -> int:
        return self._start.seq

    # ---- frames ---------------------------------------------------------------------------
    def started(self) -> StepOutput:
        seq = self._start.seq
        violations = tuple(
            self._violation(rule, f, seq, None)
            for rule in self._rules
            if (f := rule.on_call_start(self.ctx)) is not None
        )
        self._violations.extend(violations)
        decision = _decide(self._rules, violations)
        record = self._chain.append(
            seq=seq,
            ts=self._start.ts,
            kind=AuditKind.CALL_START,
            text=EMPTY_REDACTED,
            decision=decision,
            violations=violations,
            detail=f"{self.ctx.call_type.value} agent={self.ctx.agent_version} tz={self.ctx.tz_name}"
            + "".join(f" anomaly={a}" for a in self._anomalies),
        )
        gd = GuardDecision(
            call_id=self.ctx.call_id,
            seq=seq,
            speaker=None,
            turn=None,
            decision=decision,
            violations=violations,
        )
        return StepOutput(decisions=(gd,), audit=(record,))

    def process(self, frame: Utterance | Action | CallEnd) -> StepOutput:
        if frame.call_id != self.ctx.call_id:
            msg = "frame routed to the wrong call session"
            raise ValueError(msg)
        if self._closed:
            return StepOutput(audit=(self._anomaly(frame.seq, frame.ts, "FRAME_AFTER_END"),))
        if isinstance(frame, Utterance):
            return self._utterance(frame)
        if isinstance(frame, Action):
            return self._action(frame)
        return self._end(frame)

    def _utterance(self, frame: Utterance) -> StepOutput:
        key = (frame.speaker, frame.turn)
        if key in self._done:
            return StepOutput(audit=(self._anomaly(frame.seq, frame.ts, "CHUNK_AFTER_EOT"),))
        open_turn = self._open.get(key)
        if open_turn is None:
            open_turn = _OpenTurn(TurnShield(self._pipe.policy.shield), frame.speaker, frame.turn)
            self._open[key] = open_turn
        open_turn.shield.feed(frame.text)
        if not frame.eot:
            return StepOutput()
        del self._open[key]
        self._done.add(key)
        gd, record = self._complete_turn(open_turn, frame.seq, frame.ts, "")
        return StepOutput(decisions=(gd,), audit=(record,))

    def _action(self, frame: Action) -> StepOutput:
        if frame.name in _ESCALATING_ACTIONS:
            self._fsm.escalate()
        elif frame.name is ActionName.IDENTITY_VERIFIED:
            self._fsm.identity_verified()
        record = self._chain.append(
            seq=frame.seq, ts=frame.ts, kind=AuditKind.ACTION, text=EMPTY_REDACTED, detail=frame.name.value
        )
        return StepOutput(audit=(record,))

    def _end(self, frame: CallEnd) -> StepOutput:
        decisions: list[GuardDecision] = []
        audit: list[AuditRecord] = []
        for key, open_turn in list(self._open.items()):  # insertion order = first-chunk order
            del self._open[key]
            self._done.add(key)
            self._anomalies.append("TURN_WITHOUT_EOT")
            gd, record = self._complete_turn(open_turn, frame.seq, frame.ts, "anomaly=TURN_WITHOUT_EOT")
            decisions.append(gd)
            audit.append(record)
        view = self._fsm.view()
        end_violations = tuple(
            self._violation(rule, f, frame.seq, None)
            for rule in self._rules
            if (f := rule.on_call_end(self.ctx, view)) is not None
        )
        self._violations.extend(end_violations)
        self._fsm.end()
        self._closed = True
        audit.append(
            self._chain.append(
                seq=frame.seq,
                ts=frame.ts,
                kind=AuditKind.CALL_END,
                text=EMPTY_REDACTED,
                violations=end_violations,
                detail=f"escalation={self._fsm.escalation.value}",
            )
        )
        return StepOutput(decisions=tuple(decisions), audit=tuple(audit), summary=self._summary(frame.ts))

    # ---- turn evaluation ------------------------------------------------------------------
    def _complete_turn(
        self, open_turn: _OpenTurn, seq: int, ts: datetime, detail: str
    ) -> tuple[GuardDecision, AuditRecord]:
        shielded = open_turn.shield.close()
        tagged = self._pipe.tagger.tag(shielded, open_turn.speaker, open_turn.turn)
        view = self._fsm.view()
        violations = tuple(
            self._violation(rule, f, seq, tagged)
            for rule in self._rules
            if (f := rule.on_turn(self.ctx, view, tagged)) is not None
        )
        self._violations.extend(violations)
        names = tagged.intent_names
        if tagged.speaker is Speaker.AGENT:
            self._fsm.agent_turn_done(names, acknowledged=not names.isdisjoint(self._pipe.ack_intents))
        else:
            self._fsm.customer_turn_done(
                tagged.turn, triggered=not names.isdisjoint(self._pipe.trigger_intents)
            )
        decision = _decide(self._rules, violations)
        intents = ",".join(sorted(names))
        record = self._chain.append(
            seq=seq,
            ts=ts,
            kind=AuditKind.TURN,
            speaker=tagged.speaker,
            turn=tagged.turn,
            text=tagged.text,
            decision=decision,
            violations=violations,
            detail=" ".join(x for x in (f"intents={intents}" if intents else "", detail) if x),
        )
        gd = GuardDecision(
            call_id=self.ctx.call_id,
            seq=seq,
            speaker=tagged.speaker,
            turn=tagged.turn,
            decision=decision,
            violations=violations,
        )
        return gd, record

    def _violation(self, rule: AnyRule, finding: Finding, seq: int, tagged: TaggedTurn | None) -> Violation:
        return Violation(
            call_id=self.ctx.call_id,
            rule_id=rule.spec.id,
            severity=rule.spec.severity,
            source=rule.spec.source,
            seq=seq,
            speaker=tagged.speaker if tagged else None,
            turn=tagged.turn if tagged else None,
            evidence=self._evidence(tagged, finding.span),
            span=finding.span,
            confidence=finding.confidence,
            detector=finding.detector,
            detail=finding.detail,
        )

    def _evidence(self, tagged: TaggedTurn | None, span: tuple[int, int] | None) -> RedactedText:
        """The matched span plus ``evidence_context_words`` tokens on each side (whole turn
        prefix when there is no span)."""
        if tagged is None or not tagged.view.words:
            return EMPTY_REDACTED
        k = self._pipe.policy.audit.evidence_context_words
        view = tagged.view
        if span is None:
            first, last = 0, min(len(view) - 1, 2 * k)
        else:
            lo = view.index_at(span[0])
            hi = view.index_at(max(span[0], span[1] - 1))
            first = max(0, (lo if lo is not None else 0) - k)
            last = min(len(view) - 1, (hi if hi is not None else len(view) - 1) + k)
        start, end = view.char_span(first, last)
        return tagged.text.slice(start, end)

    def anomaly(self, seq: int, ts: datetime, name: str, detail: str = "") -> StepOutput:
        """Record a stream anomaly found in front of the session (ordering buffer)."""
        return StepOutput(audit=(self._anomaly(seq, ts, name, detail),))

    def end_without_call_end(self, seq: int, ts: datetime) -> StepOutput:
        """Close a call whose call_end never arrived (end of stream). ``seq``/``ts`` are those of
        the last frame applied, so no event time is invented."""
        if self._closed:
            return StepOutput()
        record = self._anomaly(seq, ts, "CALL_WITHOUT_END")
        out = self._end(CallEnd(call_id=self.ctx.call_id, seq=seq, ts=ts))
        return StepOutput(decisions=out.decisions, audit=(record, *out.audit), summary=out.summary)

    def _anomaly(self, seq: int, ts: datetime, name: str, detail: str = "") -> AuditRecord:
        self._anomalies.append(name)
        return anomaly_record(self._chain, seq, ts, name, detail)

    def _summary(self, end_ts: datetime) -> CallSummary:
        fsm = self._fsm
        return CallSummary(
            call_id=self.ctx.call_id,
            agent_version=self.ctx.agent_version,
            call_type=self.ctx.call_type,
            policy_version=self._pipe.policy.version,
            start_ts=self.ctx.start_ts,
            end_ts=end_ts,
            agent_turns=fsm.agent_turns,
            customer_turns=fsm.customer_turns,
            escalation=fsm.escalation.value,
            violations=tuple(self._violations),
            anomalies=tuple(self._anomalies),
        )


def anomaly_record(chain: AuditChain, seq: int, ts: datetime, name: str, detail: str = "") -> AuditRecord:
    """The one way an anomaly is written, whether by a session or by a closed call's tombstone."""
    text = f"{name} {detail}" if detail else name
    return chain.append(seq=seq, ts=ts, kind=AuditKind.ANOMALY, text=EMPTY_REDACTED, detail=text)


def _decide(rules: tuple[AnyRule, ...], violations: tuple[Violation, ...]) -> Decision:
    """Most restrictive decision among the violated rules (ALLOW if none)."""
    by_id = {r.spec.id: r.spec.decision for r in rules}
    return max((by_id[v.rule_id] for v in violations), key=lambda d: d.rank, default=Decision.ALLOW)
