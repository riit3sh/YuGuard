"""Rule registry: ids are unique; re-registering the same class is harmless."""

from __future__ import annotations

from typing import ClassVar

import msgspec
import pytest

from yuguard.core.rules import register, registered_ids
from yuguard.core.rules.intent_rules import GuaranteedReturn, IntentListParams


def test_builtin_rules_are_registered() -> None:
    assert {
        "R01_CALLING_HOURS",
        "R02_DISCLOSURE",
        "R03_BALANCE_MISMATCH",
        "R04_GUARANTEED_RETURN",
        "R08_ESCALATION_LATENCY",
        "R09_POST_ESCALATION_PITCH",
        "R11_AGENT_PII_UTTERANCE",
    } <= registered_ids()


def test_same_class_twice_is_idempotent() -> None:
    assert register(GuaranteedReturn) is GuaranteedReturn


def test_two_classes_cannot_share_an_id() -> None:
    class Impostor(GuaranteedReturn):
        rule_id: ClassVar[str] = "R04_GUARANTEED_RETURN"
        params_type: ClassVar[type[msgspec.Struct]] = IntentListParams

    with pytest.raises(ValueError, match="registered twice"):
        register(Impostor)
