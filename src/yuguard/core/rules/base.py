"""Rule interface. A rule is a small class: parameters come from policy YAML, logic lives here.

Each hook returns at most one ``Finding`` per event, so counts mean "violating turns" (or calls),
which keeps metrics simple and stable. The session turns findings into ``Violation`` records
with the rule's id, severity, source and decision from the policy.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, ClassVar
from zoneinfo import ZoneInfo

import msgspec

from yuguard.core.fsm import CallView
from yuguard.core.intents import TaggedTurn
from yuguard.core.policy import Policy, PolicyError, RuleSpec
from yuguard.core.types import Account, CallType, Detector


class Finding(msgspec.Struct, frozen=True, kw_only=True):
    span: tuple[int, int] | None  # character span in the turn text; None means "the turn" or "the call"
    detector: Detector
    confidence: float
    detail: str  # built from structured values only (intent names, times, amounts); never raw text


class CallContext(msgspec.Struct, frozen=True, kw_only=True):
    """Immutable facts about one call, fixed at call_start."""

    call_id: str
    agent_version: str
    call_type: CallType
    start_ts: datetime
    tz_name: str
    tz: ZoneInfo
    account: Account | None


class Rule[P: msgspec.Struct]:
    """Base rule. Every hook is optional; a rule overrides the ones it needs."""

    rule_id: ClassVar[str]
    params_type: ClassVar[type[msgspec.Struct]]

    def __init__(self, spec: RuleSpec, params: P, policy: Policy) -> None:
        self.spec = spec
        self.params = params
        self.setup(policy)

    def setup(self, policy: Policy) -> None:
        """Validate parameters against the policy and precompute. Raise PolicyError on problems."""

    def applies(self, ctx: CallContext) -> bool:
        return ctx.call_type in self.spec.applies_to

    def on_call_start(self, ctx: CallContext) -> Finding | None:  # noqa: ARG002 - optional hook
        return None

    def on_turn(self, ctx: CallContext, view: CallView, turn: TaggedTurn) -> Finding | None:  # noqa: ARG002
        return None

    def on_call_end(self, ctx: CallContext, view: CallView) -> Finding | None:  # noqa: ARG002
        return None


AnyRule = Rule[Any]


def require_intents(policy: Policy, names: tuple[str, ...] | frozenset[str]) -> None:
    """Raise PolicyError if a rule refers to an intent the policy does not define."""
    missing = sorted(n for n in names if n not in policy.intents)
    if missing:
        msg = f"unknown intents {missing}"
        raise PolicyError(msg)
