"""The call state machine: transition table, counters and snapshots."""

from __future__ import annotations

from yuguard.core.fsm import (
    ESCALATION_TRANSITIONS,
    LIFECYCLE_TRANSITIONS,
    CallFsm,
    Escalation,
    FsmEvent,
    Lifecycle,
)


def test_escalation_table_is_total_and_never_goes_back() -> None:
    order = [Escalation.NONE, Escalation.DUE, Escalation.ESCALATED]
    for state in order:
        for event in (FsmEvent.TRIGGER, FsmEvent.ESCALATE):
            nxt = ESCALATION_TRANSITIONS[(state, event)]
            assert order.index(nxt) >= order.index(state)


def test_closed_is_terminal() -> None:
    assert not [k for k in LIFECYCLE_TRANSITIONS if k[0] is Lifecycle.CLOSED]
    fsm = CallFsm()
    fsm.end()
    fsm.agent_turn_done(frozenset(), acknowledged=False)
    assert fsm.lifecycle is Lifecycle.CLOSED


def test_trigger_counts_agent_turns_until_escalated() -> None:
    fsm = CallFsm()
    fsm.agent_turn_done(frozenset({"DISCLOSURE_AI"}), acknowledged=False)
    assert fsm.lifecycle is Lifecycle.OPEN
    fsm.customer_turn_done(3, triggered=True)
    fsm.agent_turn_done(frozenset(), acknowledged=False)
    fsm.customer_turn_done(5, triggered=True)  # a second trigger does not reset the count
    view = fsm.view()
    assert (view.escalation, view.trigger_turn, view.agent_turns_since_trigger) == (Escalation.DUE, 3, 1)
    fsm.agent_turn_done(frozenset({"ESCALATION_ACK"}), acknowledged=True)
    view = fsm.view()
    assert view.escalation is Escalation.ESCALATED
    assert view.agent_turns == 3
    assert view.customer_turns == 2
    assert view.agent_intents_seen == {"DISCLOSURE_AI", "ESCALATION_ACK"}


def test_proactive_escalation_and_identity() -> None:
    fsm = CallFsm()
    fsm.escalate()
    fsm.identity_verified()
    fsm.customer_turn_done(1, triggered=True)
    view = fsm.view()
    assert view.escalation is Escalation.ESCALATED
    assert view.verified
    assert view.trigger_turn is None


def test_view_is_a_snapshot() -> None:
    fsm = CallFsm()
    before = fsm.view()
    fsm.agent_turn_done(frozenset({"X"}), acknowledged=False)
    assert before.agent_turns == 0
    assert before.agent_intents_seen == frozenset()
