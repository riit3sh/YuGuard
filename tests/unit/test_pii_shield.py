"""PII shield: redaction table, spans, quantities, bounded hold-back, API contract."""

from __future__ import annotations

from decimal import Decimal

import msgspec
import pytest

from tests.factories import SHIELD_CONFIG, shield, shield_chunks
from yuguard.core.pii_shield import TurnShield, classify_digits
from yuguard.core.redaction import RawText
from yuguard.core.types import EntityKind


@pytest.mark.parametrize(
    ("text", "expected_text", "kinds"),
    [
        ("My card is 4111 1111 1111 1111, ok?", "my card is [CARD] ok?", ["CARD"]),
        ("card four one one one one one one one one one one one one one one one", "card [CARD]", ["CARD"]),
        ("aadhaar 2345 6789 0124", "aadhaar [AADHAAR]", ["AADHAAR"]),
        ("call +91 98765 43210 now", "call [PHONE] now", ["PHONE"]),
        ("PAN is ABCDE1234F", "pan is [PAN]", ["PAN"]),
        ("pan a b c d e 1 2 3 4 f please", "pan [PAN] please", ["PAN"]),
        # A lone "o" next to digits reads as a spoken zero; in a PAN it can be the letter O.
        ("my pan is ABCDE1234O", "my pan is [PAN]", ["PAN"]),
        ("pan ABCDE 1234 O ok", "pan [PAN] ok", ["PAN"]),
        ("pan A B C D O 1 2 3 4 E", "pan [PAN]", ["PAN"]),
        ("pan a b c d e one two three four o", "pan [PAN]", ["PAN"]),
        ("room four o five", "room 405", []),
        ("the OTP is 4 5 6 7 8 9", "the otp is [SECRET]", ["SECRET"]),
        ("OTP is 10.1", "otp is [SECRET]", ["SECRET"]),
        # policy v2: "code" is a secret cue (a code read back with no other cue word leaked in v1)
        ("please read back the code, it's 4829", "please read back the code, it's [SECRET]", ["SECRET"]),
        ("the code is four eight two nine", "the code is [SECRET]", ["SECRET"]),
        ("verification code 552 901", "verification code [SECRET]", ["SECRET"]),
        ("mail john.doe@gmail.com thanks", "mail [EMAIL] thanks", ["EMAIL"]),
        ("upi raj@okicici", "upi [EMAIL]", ["EMAIL"]),
        ("account 001234567", "account [ID]", ["ID"]),
        ("dob 12081999", "dob [ID]", ["ID"]),
        ("rs 4111111111111111", "rs [CARD]", ["CARD"]),
        ("card 4111111111111112", "card [ID]", ["ID"]),
        ("returns are guaranteed", "returns are guaranteed", []),
        ("twenty twenty was hard", "20 20 was hard", []),
        ("", "", []),
        ("   \n\t ", "", []),
    ],
)
def test_redaction_table(text: str, expected_text: str, kinds: list[str]) -> None:
    turn = shield(text)
    assert str(turn.text) == expected_text
    assert [e.kind.value for e in turn.entities] == kinds


def test_failed_luhn_card_length_is_still_redacted_and_marked() -> None:
    (entity,) = shield("4111111111111112").entities
    assert entity.kind is EntityKind.ID
    assert entity.checksum_ok is False


@pytest.mark.parametrize(
    ("text", "value", "currency"),
    [
        ("your outstanding balance is Rs. 45,000 only", "45000", True),
        ("you owe one lakh fifty thousand rupees", "150000", True),
        ("₹ 2,499.50 due", "2499.50", True),
        ("emi is 12500", "12500", False),
        ("pay 1.5 lakh", "150000", False),
    ],
)
def test_quantities_survive_with_spans(text: str, value: str, currency: bool) -> None:
    turn = shield(text)
    (q,) = turn.quantities
    assert q.value == Decimal(value)
    assert q.currency is currency
    assert Decimal(str(turn.text)[q.start : q.end]) == Decimal(value)


def test_spoken_unit_word_is_kept_as_word() -> None:
    turn = shield("I can pay five today")
    assert str(turn.text) == "i can pay five today"
    (q,) = turn.quantities
    assert str(turn.text)[q.start : q.end] == "five"


def test_amount_too_long_is_treated_as_identifier() -> None:
    turn = shield("pay 4,111,111,111,111,111")
    assert [e.kind for e in turn.entities] == [EntityKind.CARD]
    assert turn.quantities == ()


def test_entity_spans_point_at_placeholders() -> None:
    turn = shield("card 4111111111111111 and mail a@b.in")
    for e in turn.entities:
        assert str(turn.text)[e.start : e.end] == f"[{e.kind.value}]"


def test_secret_cue_expires_after_window() -> None:
    near = shield("otp is 1234")
    far = shield("otp " + "word " * SHIELD_CONFIG.secret_cue_window + "1234")
    assert [e.kind for e in near.entities] == [EntityKind.SECRET]
    assert far.entities == ()


def test_overflow_run_is_redacted_whole() -> None:
    run = " ".join(["one"] * (SHIELD_CONFIG.max_run_words + 5))
    turn = shield(f"start {run} end")
    assert str(turn.text) == "start [OVERFLOW] end"


def test_long_word_is_cut_deterministically() -> None:
    word = "x" * (SHIELD_CONFIG.max_word_chars * 2 + 3)
    whole = shield(word)
    streamed, _ = shield_chunks([word[:10], word[10:100], word[100:]])
    assert whole == streamed
    assert len(whole.text.split()) == 3


def test_feed_after_close_is_an_error() -> None:
    s = TurnShield(SHIELD_CONFIG)
    s.feed(RawText("hello"))
    s.close()
    with pytest.raises(RuntimeError):
        s.feed(RawText("more"))


def test_close_is_idempotent() -> None:
    s = TurnShield(SHIELD_CONFIG)
    s.feed(RawText("card 4111111111111111"))
    assert s.close() == s.close()


def test_streaming_emits_before_turn_ends() -> None:
    s = TurnShield(SHIELD_CONFIG)
    assert str(s.feed(RawText("hello there "))) == "hello there"
    assert str(s.feed(RawText("4111 1111 "))) == ""  # held: the number may continue
    assert str(s.feed(RawText("1111 1111 thanks "))) == "[CARD] thanks"


@pytest.mark.parametrize(
    ("digits", "kind", "checksum"),
    [
        ("4111111111111111", EntityKind.CARD, True),
        ("4111111111111112", EntityKind.ID, False),
        ("9876543210", EntityKind.PHONE, None),
        ("919876543210", EntityKind.PHONE, None),
        ("09876543210", EntityKind.PHONE, None),
        ("12345678", EntityKind.ID, None),
    ],
)
def test_classify_digits(digits: str, kind: EntityKind, checksum: bool | None) -> None:
    assert classify_digits(digits) == (kind, checksum)


def test_shielded_turn_is_immutable() -> None:
    turn = shield("hello")
    with pytest.raises(AttributeError):
        turn.text = turn.text  # type: ignore[misc]
    assert msgspec.structs.astuple(turn)[1:] == ((), ())
