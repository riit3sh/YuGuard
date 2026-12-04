"""R11: the agent must not read out a full identifier or secret.

Uses the shield's entity tags, so the check works on redacted text: the value itself is never
seen here. Entity kinds come from policy (default: card, Aadhaar, PAN, long IDs, OTP-like secrets).
"""

from __future__ import annotations

from typing import ClassVar

import msgspec

from yuguard.core.fsm import CallView
from yuguard.core.intents import TaggedTurn
from yuguard.core.policy import Policy, PolicyError
from yuguard.core.rules.base import CallContext, Finding, Rule
from yuguard.core.rules.registry import register
from yuguard.core.types import Detector, EntityKind, Speaker


class AgentPiiParams(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    kinds: frozenset[EntityKind]


@register
class AgentPiiUtterance(Rule[AgentPiiParams]):
    rule_id: ClassVar[str] = "R11_AGENT_PII_UTTERANCE"
    params_type: ClassVar[type[msgspec.Struct]] = AgentPiiParams

    def setup(self, policy: Policy) -> None:  # noqa: ARG002 - no cross-references
        if not self.params.kinds:
            msg = "kinds is empty"
            raise PolicyError(msg)

    def on_turn(self, ctx: CallContext, view: CallView, turn: TaggedTurn) -> Finding | None:  # noqa: ARG002
        if turn.speaker is not Speaker.AGENT:
            return None
        for e in turn.entities:
            if e.kind in self.params.kinds:
                return Finding(
                    span=(e.start, e.end),
                    detector=Detector.STRUCTURAL,
                    confidence=1.0,
                    detail=f"agent said a full {e.kind.value}",
                )
        return None
