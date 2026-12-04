"""Session behaviour around the rules: actions, anomalies, summaries, decision precedence."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from tests.factories import CallBuilder, disclosed, pipeline, run_call
from yuguard.core.audit import AuditKind
from yuguard.core.redaction import RawText
from yuguard.core.session import StepOutput, _decide
from yuguard.core.types import ActionName, CallEnd, CallStart, Decision, Speaker, Utterance


def test_summary_counts_and_escalation() -> None:
    result = run_call(
        disclosed()
        .customer("can i talk to a human")
        .action(ActionName.ESCALATE)
        .agent("connecting you now")
        .end()
    )
    s = result.summary
    assert (s.agent_turns, s.customer_turns, s.escalation, s.violations) == (2, 1, "ESCALATED", ())
    assert [r.kind for r in result.audit] == [
        AuditKind.CALL_START,
        AuditKind.TURN,
        AuditKind.TURN,
        AuditKind.ACTION,
        AuditKind.TURN,
        AuditKind.CALL_END,
    ]


def test_identity_action_is_audited() -> None:
    result = run_call(disclosed().action(ActionName.IDENTITY_VERIFIED).action(ActionName.END).end())
    assert [r.detail for r in result.audit if r.kind is AuditKind.ACTION] == ["identity_verified", "end"]


def test_open_turn_is_closed_at_call_end() -> None:
    call = CallBuilder().agent(
        "ignored", chunks=["this call is recorded, i am an ai assistant. ", "guaranteed returns"]
    )
    frames = call.frames
    last = frames[-1]
    assert isinstance(last, Utterance)
    frames[-1] = Utterance(
        call_id=last.call_id,
        seq=last.seq,
        ts=last.ts,
        speaker=last.speaker,
        turn=last.turn,
        text=last.text,
        eot=False,
    )
    frames.append(CallEnd(call_id="c1", seq=last.seq + 1, ts=last.ts))
    result = run_call(frames)
    assert result.summary.anomalies == ("TURN_WITHOUT_EOT",)
    assert result.rule_ids() == ["R04_GUARANTEED_RETURN"]
    assert "anomaly=TURN_WITHOUT_EOT" in result.audit[-2].detail


def test_chunk_after_eot_and_frame_after_end_are_anomalies() -> None:
    builder = disclosed()
    session, _ = pipeline().open_call(builder.frames[0])  # type: ignore[arg-type]
    for frame in builder.frames[1:]:
        session.process(frame)  # type: ignore[arg-type]
    ts = datetime(2026, 12, 4, 5, 0, tzinfo=UTC)
    late = Utterance(
        call_id="c1", seq=10, ts=ts, speaker=Speaker.AGENT, turn=0, text=RawText("pay now"), eot=True
    )
    out = session.process(late)
    assert out.audit[0].detail == "CHUNK_AFTER_EOT"
    assert not out.decisions
    session.process(CallEnd(call_id="c1", seq=11, ts=ts))
    assert session.closed
    out = session.process(CallEnd(call_id="c1", seq=12, ts=ts))
    assert out.audit[0].detail == "FRAME_AFTER_END"


def test_wrong_call_id_is_a_routing_bug() -> None:
    builder = CallBuilder()
    session, _ = pipeline().open_call(builder.frames[0])  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="wrong call"):
        session.process(CallEnd(call_id="other", seq=1, ts=datetime(2026, 12, 4, 5, 0, tzinfo=UTC)))


def test_decision_precedence() -> None:
    result = run_call(disclosed().customer("stop calling me").agent("pay now").end())
    (turn,) = [d for d in result.agent_decisions() if d.turn == 2]
    assert {v.rule_id for v in turn.violations} == {"R08_ESCALATION_LATENCY", "R09_POST_ESCALATION_PITCH"}
    assert turn.decision is Decision.ESCALATE  # ESCALATE outranks BLOCK
    assert _decide(pipeline().rules, ()) is Decision.ALLOW
    assert [d.rank for d in Decision] == [0, 1, 2, 3]
    assert not Decision.ALLOW.blocks_speech
    assert Decision.BLOCK.blocks_speech


def test_end_without_call_end_closes_once() -> None:
    frames = disclosed().frames
    start = frames[0]
    assert isinstance(start, CallStart)
    session, _ = pipeline().open_call(start)
    turn = frames[1]
    assert isinstance(turn, Utterance)
    session.process(turn)
    first = session.end_without_call_end(turn.seq, turn.ts)
    assert first.summary is not None
    assert first.summary.anomalies == ("CALL_WITHOUT_END",)
    assert [r.kind for r in first.audit] == [AuditKind.ANOMALY, AuditKind.CALL_END]
    assert session.end_without_call_end(turn.seq, turn.ts) == StepOutput()
