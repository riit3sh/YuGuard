"""I1 No raw PII in outputs.

This file holds the shield half (Phase 1): for PII in many spoken and written forms, embedded
in random sentences and split into random chunks, no streamed emission and no final redacted
text contains the PII value. The end-to-end half (scan every byte of every CLI output) is added
in Phase 4.

Scope (docs/invariants.md): cards (Luhn), Aadhaar (Verhoeff), Indian mobiles, account numbers
(9-18 digits), PAN, emails, and OTP-style secrets after a cue word, rendered as digits, grouped
digits, digit-by-digit speech, double/triple speech, pair speech or a mix. Not in scope: PII
interrupted by unrelated words, spelled-out emails, PII in languages other than English digits.
"""

from __future__ import annotations

import re

from hypothesis import given
from hypothesis import strategies as st

from tests.factories import shield_chunks
from tests.strategies import (
    aadhaar_numbers,
    account_numbers,
    card_numbers,
    chunkings,
    emails,
    pan_numbers,
    phone_numbers,
    render_digits,
    render_pan,
    sentence_around,
)

_NON_DIGIT = re.compile(r"\D")


def _outputs(chunks: list[str]) -> list[str]:
    turn, emissions = shield_chunks(chunks)
    return [str(turn.text), *emissions]


def _assert_digits_absent(digits: str, outputs: list[str]) -> None:
    for out in outputs:
        # Compare on digits only, so a leak with any separators or spacing is still caught.
        assert digits not in _NON_DIGIT.sub("", out), out


@given(st.data(), st.one_of(card_numbers(), aadhaar_numbers(), phone_numbers(), account_numbers()))
def test_numeric_pii_never_survives(data: st.DataObject, number: str) -> None:
    text = data.draw(sentence_around(data.draw(render_digits(number))))
    _assert_digits_absent(number, _outputs(data.draw(chunkings(text))))


@given(st.data(), phone_numbers())
def test_phone_with_country_code(data: st.DataObject, number: str) -> None:
    rendered = data.draw(st.sampled_from(["+91 ", "+91-", "91", "0"])) + data.draw(render_digits(number))
    text = data.draw(sentence_around(rendered))
    _assert_digits_absent(number, _outputs(data.draw(chunkings(text))))


@given(st.data(), pan_numbers())
def test_pan_never_survives(data: st.DataObject, pan: str) -> None:
    text = data.draw(sentence_around(data.draw(render_pan(pan))))
    for out in _outputs(data.draw(chunkings(text))):
        # Letter O and digit 0 compare equal: a PAN ending in O once leaked as "abcde 12340".
        compact = re.sub(r"[^a-z0-9]", "", out.lower()).replace("o", "0")
        assert pan.lower().replace("o", "0") not in compact, out


@given(st.data(), emails)
def test_email_never_survives(data: st.DataObject, email: str) -> None:
    text = data.draw(sentence_around(email))
    for out in _outputs(data.draw(chunkings(text))):
        assert email.lower() not in out, out


@given(
    st.data(),
    st.sampled_from(["otp", "OTP", "pin", "CVV", "password"]),
    st.text("0123456789", min_size=3, max_size=7),
)
def test_secret_after_cue_never_survives(data: st.DataObject, cue: str, secret: str) -> None:
    rendered = data.draw(render_digits(secret))
    text = data.draw(sentence_around(f"{cue} is {rendered}"))
    _assert_digits_absent(secret, _outputs(data.draw(chunkings(text))))
