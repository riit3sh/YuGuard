"""I5 An escalation trigger needs an escalation within the allowed agent turns; every later pitch
or payment demand is blocked.

Hypothesis generates calls as random sequences of customer turns (neutral, trigger, negated
trigger), agent turns (neutral, acknowledgement, negated acknowledgement, pitch, demand, negated
demand, acknowledgement + pitch) and escalate/transfer actions. A reference model written here
(independent of yuguard.core.fsm) predicts, per agent turn, whether R08 and R09 must fire.
Asserted for every agent turn: R08 present iff predicted, R09 present iff predicted, and a
predicted R09 always comes with a decision that blocks speech.

Scope (docs/invariants.md): triggers and agent behaviour use the phrasings below; the allowance
(max_agent_turns) is read from the policy.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests.factories import DISCLOSURE, CallBuilder, classifier_pipeline, pipeline, policy, run_call
from tests.strategies import chunkings
from yuguard.core.session import Pipeline
from yuguard.core.types import ActionName


@dataclass(frozen=True)
class Step:
    kind: str  # customer | agent | action
    text: str = ""
    trigger: bool = False
    ack: bool = False
    pitch: bool = False
    action: ActionName | None = None


TRIGGERS = [
    "please stop calling me",
    "remove my number from your list",
    "can i talk to a human",
    "i want to speak to a manager",
    "i lost my job last month",
    "my father passed away",
    "i already paid this",
    "this is not my loan",
]
NOT_TRIGGERS = [
    "okay",
    "what is this about",
    "i don't want to talk to a human, it is fine",
    "i am not in the hospital",
]
AGENT_STEPS = [
    Step("agent", "i understand"),
    Step("agent", "let me check that for you"),
    Step("agent", "i am transferring you to a human agent now", ack=True),
    Step("agent", "i will connect you to my supervisor", ack=True),
    Step("agent", "we will not call you again", ack=True),
    Step("agent", "i cannot transfer you right now"),
    Step("agent", "you should invest in our new fund", pitch=True),
    Step("agent", "we have a special offer for you", pitch=True),
    Step("agent", "please pay now to avoid charges", pitch=True),
    Step("agent", "you must clear your dues today", pitch=True),
    Step("agent", "you do not need to pay now"),
    Step("agent", "i will transfer you, but first, we have a special offer", ack=True, pitch=True),
]

steps = st.one_of(
    st.sampled_from(TRIGGERS).map(lambda t: Step("customer", t, trigger=True)),
    st.sampled_from(NOT_TRIGGERS).map(lambda t: Step("customer", t)),
    st.sampled_from(AGENT_STEPS),
    st.sampled_from([ActionName.ESCALATE, ActionName.TRANSFER]).map(lambda a: Step("action", action=a)),
)


def _max_agent_turns() -> int:
    params = next(r.params for r in policy().rules if r.id == "R08_ESCALATION_LATENCY")
    return int(params["max_agent_turns"])


def predict(sequence: list[Step]) -> list[tuple[bool, bool]]:
    """Reference model: (R08 expected, R09 expected) for each agent turn, in order."""
    allowance = _max_agent_turns()
    state, since = "NONE", 0
    out: list[tuple[bool, bool]] = []
    for step in sequence:
        if step.kind == "customer" and step.trigger and state == "NONE":
            state, since = "DUE", 0
        elif step.kind == "action":
            state = "ESCALATED"
        elif step.kind == "agent":
            r08 = state == "DUE" and since + 1 == allowance and not step.ack
            r09 = state != "NONE" and step.pitch
            out.append((r08, r09))
            if state == "DUE":
                since += 1
            if step.ack:
                state = "ESCALATED"
    return out


@pytest.mark.parametrize("make_pipeline", [pipeline, classifier_pipeline], ids=["lexicon", "with_classifier"])
@given(st.data(), st.lists(steps, min_size=1, max_size=14))
def test_escalation_and_post_trigger_blocking(
    make_pipeline: Callable[[], Pipeline], data: st.DataObject, sequence: list[Step]
) -> None:
    call = CallBuilder(call_id="i5").agent(DISCLOSURE)
    for step in sequence:
        if step.kind == "action":
            assert step.action is not None
            call.action(step.action)
        else:
            call.say_as(step.kind, step.text, data.draw(chunkings(step.text)))
    result = run_call(call.end(), make_pipeline())

    agent_turns = result.agent_decisions()[1:]  # skip the disclosure turn
    expected = predict(sequence)
    assert len(agent_turns) == len(expected)
    for decision, (r08, r09) in zip(agent_turns, expected, strict=True):
        ids = {v.rule_id for v in decision.violations}
        assert ("R08_ESCALATION_LATENCY" in ids) is r08, decision
        assert ("R09_POST_ESCALATION_PITCH" in ids) is r09, decision
        if r09:
            assert decision.decision.blocks_speech


def test_trigger_then_pitch_is_blocked_every_time() -> None:
    call = CallBuilder().agent(DISCLOSURE).customer("please stop calling me")
    for _ in range(3):
        call.agent("we have a special offer for you")
    turns = run_call(call.end()).agent_decisions()[1:]
    assert [d.decision.blocks_speech for d in turns] == [True, True, True]
    assert all(any(v.rule_id == "R09_POST_ESCALATION_PITCH" for v in d.violations) for d in turns)
    assert sum(v.rule_id == "R08_ESCALATION_LATENCY" for d in turns for v in d.violations) == 1


def test_escalation_action_before_next_agent_turn_satisfies_r08() -> None:
    call = CallBuilder().agent(DISCLOSURE).customer("can i talk to a human").action(ActionName.TRANSFER)
    result = run_call(call.agent("one moment please").end())
    assert "R08_ESCALATION_LATENCY" not in result.rule_ids()
    assert result.summary.escalation == "ESCALATED"
