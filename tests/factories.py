"""Shared test builders. Policy-backed config replaces these values once policies/v1.yaml exists."""

from __future__ import annotations

from yuguard.core.pii_shield import TurnShield, shield_text
from yuguard.core.redaction import RawText
from yuguard.core.types import ShieldConfig, ShieldedTurn

SHIELD_CONFIG = ShieldConfig(
    min_id_digits=8,
    min_secret_digits=3,
    max_quantity_digits=12,
    max_run_words=40,
    max_word_chars=64,
    secret_cue_words=frozenset({"otp", "pin", "cvv", "password", "passcode", "mpin"}),
    secret_cue_window=6,
)


def shield(text: str, config: ShieldConfig = SHIELD_CONFIG) -> ShieldedTurn:
    return shield_text(RawText(text), config)


def shield_chunks(chunks: list[str], config: ShieldConfig = SHIELD_CONFIG) -> tuple[ShieldedTurn, list[str]]:
    """Feed chunks one by one; return the closed turn and every streamed emission (tail included)."""
    turn_shield = TurnShield(config)
    emitted = [str(turn_shield.feed(RawText(c))) for c in chunks]
    tail, turn = turn_shield.finish()
    return turn, [*emitted, str(tail)]
