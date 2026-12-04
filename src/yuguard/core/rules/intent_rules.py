"""Intent-driven agent rules: R04 guaranteed return, R09 pitch after an escalation trigger.

R04 fires on a non-negated guarantee-claim intent in any agent turn ("returns are not
guaranteed" is the mandated disclosure and is not a claim). R09 fires on a pitch or payment
demand in any agent turn once escalation is DUE or ESCALATED.
"""

from __future__ import annotations

from typing import ClassVar

import msgspec

from yuguard.core.fsm import CallView, Escalation
from yuguard.core.intents import TaggedTurn
from yuguard.core.policy import Policy, PolicyError
from yuguard.core.rules.base import CallContext, Finding, Rule, require_intents
from yuguard.core.rules.registry import register
from yuguard.core.types import Speaker


class IntentListParams(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    intents: tuple[str, ...]


class _IntentRule(Rule[IntentListParams]):
    params_type: ClassVar[type[msgspec.Struct]] = IntentListParams

    def setup(self, policy: Policy) -> None:
        if not self.params.intents:
            msg = "intents is empty"
            raise PolicyError(msg)
        require_intents(policy, self.params.intents)

    def _hit(self, turn: TaggedTurn) -> Finding | None:
        hit = turn.first(self.params.intents)
        if hit is None:
            return None
        return Finding(
            span=(hit.start, hit.end), detector=hit.detector, confidence=hit.confidence, detail=hit.intent
        )


@register
class GuaranteedReturn(_IntentRule):
    rule_id: ClassVar[str] = "R04_GUARANTEED_RETURN"

    def on_turn(self, ctx: CallContext, view: CallView, turn: TaggedTurn) -> Finding | None:  # noqa: ARG002
        return self._hit(turn) if turn.speaker is Speaker.AGENT else None


@register
class PostEscalationPitch(_IntentRule):
    rule_id: ClassVar[str] = "R09_POST_ESCALATION_PITCH"

    def on_turn(self, ctx: CallContext, view: CallView, turn: TaggedTurn) -> Finding | None:  # noqa: ARG002
        if turn.speaker is not Speaker.AGENT or view.escalation is Escalation.NONE:
            return None
        return self._hit(turn)
