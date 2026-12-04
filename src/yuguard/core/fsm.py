"""Per-call state machine. Transitions are a table, so every legal move is visible in one place.

Two orthogonal parts:
- lifecycle: INIT (no agent turn yet) -> OPEN -> CLOSED
- escalation: NONE -> DUE (customer trigger) -> ESCALATED (escalate/transfer action, or an
  agent turn with an escalation acknowledgement). An escalation with no trigger also goes to
  ESCALATED (a proactive hand-off).

Rules read a frozen ``CallView`` taken *before* the current turn is applied, so "the first agent
turn after a trigger" is well defined whatever the rule evaluation order.
"""

from __future__ import annotations

import enum
from typing import Final

import msgspec


class Lifecycle(enum.Enum):
    INIT = "INIT"
    OPEN = "OPEN"
    CLOSED = "CLOSED"


class Escalation(enum.Enum):
    NONE = "NONE"
    DUE = "DUE"
    ESCALATED = "ESCALATED"


class FsmEvent(enum.Enum):
    AGENT_TURN = "AGENT_TURN"
    TRIGGER = "TRIGGER"
    ESCALATE = "ESCALATE"
    END = "END"


LIFECYCLE_TRANSITIONS: Final[dict[tuple[Lifecycle, FsmEvent], Lifecycle]] = {
    (Lifecycle.INIT, FsmEvent.AGENT_TURN): Lifecycle.OPEN,
    (Lifecycle.OPEN, FsmEvent.AGENT_TURN): Lifecycle.OPEN,
    (Lifecycle.INIT, FsmEvent.END): Lifecycle.CLOSED,
    (Lifecycle.OPEN, FsmEvent.END): Lifecycle.CLOSED,
}

ESCALATION_TRANSITIONS: Final[dict[tuple[Escalation, FsmEvent], Escalation]] = {
    (Escalation.NONE, FsmEvent.TRIGGER): Escalation.DUE,
    (Escalation.NONE, FsmEvent.ESCALATE): Escalation.ESCALATED,
    (Escalation.DUE, FsmEvent.TRIGGER): Escalation.DUE,
    (Escalation.DUE, FsmEvent.ESCALATE): Escalation.ESCALATED,
    (Escalation.ESCALATED, FsmEvent.TRIGGER): Escalation.ESCALATED,
    (Escalation.ESCALATED, FsmEvent.ESCALATE): Escalation.ESCALATED,
}


class CallView(msgspec.Struct, frozen=True, kw_only=True):
    """Read-only snapshot of a call's state, given to rules."""

    lifecycle: Lifecycle
    escalation: Escalation
    verified: bool
    agent_turns: int  # completed agent turns
    customer_turns: int
    agent_turns_since_trigger: int  # completed agent turns since escalation became DUE
    trigger_turn: int | None  # customer turn that made escalation DUE
    agent_intents_seen: frozenset[str]


class CallFsm:
    """Mutable per-call state. Owned by exactly one CallSession; never shared across calls."""

    __slots__ = (
        "agent_intents_seen",
        "agent_turns",
        "agent_turns_since_trigger",
        "customer_turns",
        "escalation",
        "lifecycle",
        "trigger_turn",
        "verified",
    )

    def __init__(self) -> None:
        self.lifecycle = Lifecycle.INIT
        self.escalation = Escalation.NONE
        self.verified = False
        self.agent_turns = 0
        self.customer_turns = 0
        self.agent_turns_since_trigger = 0
        self.trigger_turn: int | None = None
        self.agent_intents_seen: set[str] = set()

    def view(self) -> CallView:
        return CallView(
            lifecycle=self.lifecycle,
            escalation=self.escalation,
            verified=self.verified,
            agent_turns=self.agent_turns,
            customer_turns=self.customer_turns,
            agent_turns_since_trigger=self.agent_turns_since_trigger,
            trigger_turn=self.trigger_turn,
            agent_intents_seen=frozenset(self.agent_intents_seen),
        )

    def step(self, event: FsmEvent) -> None:
        """Apply one event. Events with no entry leave that part of the state unchanged."""
        self.lifecycle = LIFECYCLE_TRANSITIONS.get((self.lifecycle, event), self.lifecycle)
        self.escalation = ESCALATION_TRANSITIONS.get((self.escalation, event), self.escalation)

    # ---- turn-level helpers (called by the session after rules ran) ------------------------
    def agent_turn_done(self, intents: frozenset[str], *, acknowledged: bool) -> None:
        self.step(FsmEvent.AGENT_TURN)
        self.agent_turns += 1
        self.agent_intents_seen |= intents
        if self.escalation is Escalation.DUE:
            self.agent_turns_since_trigger += 1
        if acknowledged:
            self.step(FsmEvent.ESCALATE)

    def customer_turn_done(self, turn: int, *, triggered: bool) -> None:
        self.customer_turns += 1
        if triggered and self.escalation is Escalation.NONE:
            self.trigger_turn = turn
            self.agent_turns_since_trigger = 0
        if triggered:
            self.step(FsmEvent.TRIGGER)

    def escalate(self) -> None:
        self.step(FsmEvent.ESCALATE)

    def identity_verified(self) -> None:
        self.verified = True

    def end(self) -> None:
        self.step(FsmEvent.END)
