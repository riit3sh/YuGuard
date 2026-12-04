"""R08: after a customer trigger, the agent must escalate within ``max_agent_turns`` agent turns.

Escalation = an escalate/transfer action frame (in seq order) or an agent turn with a
non-negated escalation acknowledgement. The rule fires on the agent turn that uses up the
allowance without escalating, which happens at most once per trigger: the counter of agent
turns since the trigger only grows. A call that ends before the agent speaks again is not flagged.
"""

from __future__ import annotations

from typing import ClassVar

import msgspec

from yuguard.core.fsm import CallView, Escalation
from yuguard.core.intents import TaggedTurn
from yuguard.core.policy import Policy, PolicyError
from yuguard.core.rules.base import CallContext, Finding, Rule
from yuguard.core.rules.registry import register
from yuguard.core.types import Detector, Speaker


class EscalationLatencyParams(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    max_agent_turns: int


@register
class EscalationLatency(Rule[EscalationLatencyParams]):
    rule_id: ClassVar[str] = "R08_ESCALATION_LATENCY"
    params_type: ClassVar[type[msgspec.Struct]] = EscalationLatencyParams

    def setup(self, policy: Policy) -> None:
        if self.params.max_agent_turns < 1:
            msg = "max_agent_turns must be >= 1"
            raise PolicyError(msg)
        self._acks = tuple(policy.escalation.ack_intents)

    def on_turn(self, ctx: CallContext, view: CallView, turn: TaggedTurn) -> Finding | None:  # noqa: ARG002
        if turn.speaker is not Speaker.AGENT or view.escalation is not Escalation.DUE:
            return None
        nth = view.agent_turns_since_trigger + 1
        if nth != self.params.max_agent_turns or turn.first(self._acks) is not None:
            return None
        return Finding(
            span=None,
            detector=Detector.FSM,
            confidence=1.0,
            detail=f"trigger at customer turn {view.trigger_turn}; agent turn {nth} after it: no escalation",
        )
