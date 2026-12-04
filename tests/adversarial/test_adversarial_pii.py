"""Adversarial inputs: split PII at every offset, unicode tricks, odd spacing, junk input."""

from __future__ import annotations

import re

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests.factories import shield, shield_chunks
from yuguard.core.types import EntityKind

CARD = "4111111111111111"
_NON_DIGIT = re.compile(r"\D")


def _no_card(outputs: list[str]) -> None:
    for out in outputs:
        assert CARD not in _NON_DIGIT.sub("", out), out


@pytest.mark.parametrize("cut", range(1, len("card 4111 1111 1111 1111 thanks")))
def test_card_split_at_every_offset(cut: int) -> None:
    text = "card 4111 1111 1111 1111 thanks"
    turn, emissions = shield_chunks([text[:cut], text[cut:]])
    assert str(turn.text) == "card [CARD] thanks"
    _no_card([str(turn.text), *emissions])


@pytest.mark.parametrize(
    "text",
    [
        "４１１１ １１１１ １１１１ １１１１",  # full-width digits
        "४१११ १११११११११११११",  # Devanagari digits
        "4111\u200b1111\u200b1111\u200b1111",  # zero-width spaces inside the number
        "4111\u00a01111\u00a01111\u00a01111",  # no-break spaces
        "4111-1111.1111/1111",  # mixed separators
        "4111, 1111, 1111, 1111",  # ASR-style commas
        "card4111111111111111",  # glued to a word
        "four one one one double one one one one one one triple one one one",
        "forty one eleven eleven eleven eleven eleven eleven eleven",
        "4111 one one one one 1111 one one one one",
    ],
)
def test_obfuscated_card_forms(text: str) -> None:
    turn = shield(text)
    _no_card([str(turn.text)])
    assert turn.entities


def test_redaction_never_crashes_on_hostile_input() -> None:
    hostile = "".join(chr(c) for c in range(0x20, 0x3000, 7)) + "\x00퟿\U0001f600" * 50
    turn = shield(hostile)
    assert isinstance(str(turn.text), str)


@given(st.text(min_size=0, max_size=300))
def test_any_unicode_is_handled(text: str) -> None:
    turn = shield(text)
    for e in turn.entities:
        assert str(turn.text)[e.start : e.end] == f"[{e.kind.value}]"
    for q in turn.quantities:
        assert 0 <= q.start <= q.end <= len(turn.text)


def test_many_numbers_in_one_turn() -> None:
    text = "my card 4111111111111111 phone 9876543210 and emi 12500 rupees"
    turn = shield(text)
    assert [e.kind for e in turn.entities] == [EntityKind.CARD, EntityKind.PHONE]
    assert [str(q.value) for q in turn.quantities] == ["12500"]
