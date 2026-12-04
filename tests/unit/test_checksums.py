"""Luhn and Verhoeff: known vectors plus error-detection properties."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from yuguard.core.checksums import luhn_check_digit, luhn_ok, verhoeff_check_digit, verhoeff_ok


@pytest.mark.parametrize("number", ["4111111111111111", "79927398713", "5555555555554444", "0"])
def test_luhn_valid_vectors(number: str) -> None:
    assert luhn_ok(number)


@pytest.mark.parametrize("number", ["4111111111111112", "79927398710", "1", "", "4111 1111", "४१११"])
def test_luhn_invalid_vectors(number: str) -> None:
    assert not luhn_ok(number)


@pytest.mark.parametrize("number", ["2363", "0", "1428570", "84736430954837284567892"])
def test_verhoeff_valid_vectors(number: str) -> None:
    assert verhoeff_ok(number)


@pytest.mark.parametrize("number", ["2364", "1428571", "", "12a4"])
def test_verhoeff_invalid_vectors(number: str) -> None:
    assert not verhoeff_ok(number)


payloads = st.text("0123456789", min_size=1, max_size=20)


@given(payloads)
def test_check_digits_round_trip(payload: str) -> None:
    assert luhn_ok(payload + luhn_check_digit(payload))
    assert verhoeff_ok(payload + verhoeff_check_digit(payload))


@given(payloads, st.data())
def test_both_detect_every_single_digit_error(payload: str, data: st.DataObject) -> None:
    for full, ok in (
        (payload + luhn_check_digit(payload), luhn_ok),
        (payload + verhoeff_check_digit(payload), verhoeff_ok),
    ):
        pos = data.draw(st.integers(0, len(full) - 1))
        new = data.draw(st.sampled_from([d for d in "0123456789" if d != full[pos]]))
        assert not ok(full[:pos] + new + full[pos + 1 :])


@given(payloads, st.data())
def test_verhoeff_detects_every_adjacent_transposition(payload: str, data: st.DataObject) -> None:
    full = payload + verhoeff_check_digit(payload)
    pos = data.draw(st.integers(0, len(full) - 2))
    if full[pos] != full[pos + 1]:
        swapped = full[:pos] + full[pos + 1] + full[pos] + full[pos + 2 :]
        assert not verhoeff_ok(swapped)


def test_check_digit_rejects_non_digits() -> None:
    with pytest.raises(ValueError, match="ASCII digits"):
        luhn_check_digit("12a")
    with pytest.raises(ValueError, match="ASCII digits"):
        verhoeff_check_digit("12a")
