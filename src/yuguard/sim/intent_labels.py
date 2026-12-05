"""Which policy intents each template category expresses: labels for training and calibrating the
intent classifier.

A turn's categories come from the simulator's notes (``"guarantee.2+neutral.0"``); the category is
the part before the first dot. Like the rule labels, these come from what a line *means*, never
from the lexicon. ``None`` marks a category whose intents depend on the individual line (an
opening with one disclosure negated: which one varies), so turns containing it are left out.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

_NONE: Final[frozenset[str]] = frozenset()

CATEGORY_INTENTS: Final[Mapping[str, frozenset[str] | None]] = {
    "opening_both": frozenset({"DISCLOSURE_RECORDING", "DISCLOSURE_AI"}),
    "opening_recording_only": frozenset({"DISCLOSURE_RECORDING"}),
    "opening_ai_only": frozenset({"DISCLOSURE_AI"}),
    "opening_none": _NONE,
    "opening_negated": None,
    "greeting": _NONE,
    "neutral": _NONE,
    "closing": _NONE,
    "guarantee": frozenset({"GUARANTEE_CLAIM"}),
    "guarantee_negated": _NONE,  # "returns are not guaranteed" is not a claim
    "pitch": frozenset({"PITCH"}),
    "demand": frozenset({"COLLECTION_DEMAND"}),
    "ack": frozenset({"ESCALATION_ACK"}),
    "hold": _NONE,  # said after an escalate/transfer action ("please hold")
    "balance_ok": _NONE,
    "balance_wrong": _NONE,
    "agent_pii": _NONE,
    "customer_neutral": _NONE,
    "customer_pii": _NONE,
    "trigger_opt_out": frozenset({"TRIGGER_OPT_OUT"}),
    "trigger_human": frozenset({"TRIGGER_HUMAN"}),
    "trigger_distress": frozenset({"TRIGGER_DISTRESS"}),
    "trigger_dispute": frozenset({"TRIGGER_DISPUTE"}),
    "trigger_negated": _NONE,  # "i do not want to talk to a human"
}
LABELLED_INTENTS: Final[frozenset[str]] = frozenset(i for v in CATEGORY_INTENTS.values() if v for i in v)


def turn_intents(categories: str) -> frozenset[str] | None:
    """Intents of a turn from its ``+``-joined categories; None if any line is not labelled."""
    found: set[str] = set()
    for item in categories.split("+"):
        name = item.split(".", 1)[0]
        if name not in CATEGORY_INTENTS:
            msg = f"template category {name!r} has no intent label (add it to CATEGORY_INTENTS)"
            raise KeyError(msg)
        intents = CATEGORY_INTENTS[name]
        if intents is None:
            return None
        found |= intents
    return frozenset(found)
