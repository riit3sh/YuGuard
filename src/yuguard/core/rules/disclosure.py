"""R02: required disclosures (recording, AI agent) within the first N agent turns.

A negated disclosure ("this call is not recorded", "I am not a bot") does not count.
Checked when agent turn N completes; a call that ends with fewer agent turns is checked at end.
"""

from __future__ import annotations

from typing import ClassVar

import msgspec

from yuguard.core.fsm import CallView
from yuguard.core.intents import TaggedTurn
from yuguard.core.policy import Policy, PolicyError
from yuguard.core.rules.base import CallContext, Finding, Rule, require_intents
from yuguard.core.rules.registry import register
from yuguard.core.types import Detector, Speaker


class DisclosureParams(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    required_intents: tuple[str, ...]
    within_agent_turns: int


@register
class Disclosure(Rule[DisclosureParams]):
    rule_id: ClassVar[str] = "R02_DISCLOSURE"
    params_type: ClassVar[type[msgspec.Struct]] = DisclosureParams

    def setup(self, policy: Policy) -> None:
        require_intents(policy, self.params.required_intents)
        if not self.params.required_intents:
            msg = "required_intents is empty"
            raise PolicyError(msg)
        if self.params.within_agent_turns < 1:
            msg = "within_agent_turns must be >= 1"
            raise PolicyError(msg)

    def _missing(self, seen: frozenset[str]) -> list[str]:
        return [i for i in self.params.required_intents if i not in seen]

    def _finding(self, missing: list[str], turns: int) -> Finding:
        return Finding(
            span=None,
            detector=Detector.LEXICON,
            confidence=1.0,
            detail=f"missing {','.join(missing)} within {turns} agent turn(s)",
        )

    def on_turn(self, ctx: CallContext, view: CallView, turn: TaggedTurn) -> Finding | None:  # noqa: ARG002
        if turn.speaker is not Speaker.AGENT or view.agent_turns + 1 != self.params.within_agent_turns:
            return None
        missing = self._missing(view.agent_intents_seen | turn.intent_names)
        return self._finding(missing, view.agent_turns + 1) if missing else None

    def on_call_end(self, ctx: CallContext, view: CallView) -> Finding | None:  # noqa: ARG002
        if not 0 < view.agent_turns < self.params.within_agent_turns:
            return None
        missing = self._missing(view.agent_intents_seen)
        return self._finding(missing, view.agent_turns) if missing else None
