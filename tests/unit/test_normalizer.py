"""Normalizer: word canonicalization and number grammar (table + round-trip properties)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests.strategies import DIGIT_WORDS, TEEN_WORDS, TENS_WORDS
from yuguard.core.normalizer import NumberGroup, Token, lex, normalize_word, parse_numbers


def parse(text: str) -> list[NumberGroup | Token]:
    return parse_numbers(lex([normalize_word(w) for w in text.split()]))


def groups(text: str) -> list[tuple[str, bool]]:
    return [(g.digits, g.composed) for g in parse(text) if isinstance(g, NumberGroup)]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Hello", "hello"),
        ("GUA\u200bRANTEED", "guaranteed"),
        ("４１１１", "4111"),
        ("४५६", "456"),
        ("Straße", "strasse"),
        ("¨", "̈"),
        ("\u200b", ""),
    ],
)
def test_normalize_word(raw: str, expected: str) -> None:
    assert normalize_word(raw) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("four one one one", [("4", False), ("1", False), ("1", False), ("1", False)]),
        ("one lakh fifty thousand", [("150000", True)]),
        ("1,50,000", [("150000", True)]),
        ("1,500,000", [("1500000", True)]),
        ("45,000.50", [("45000.5", True)]),
        ("1.5 crore", [("15000000", True)]),
        ("5 lakh 50 thousand", [("550000", True)]),
        ("twelve lakh", [("1200000", True)]),
        ("eleven hundred", [("1100", True)]),
        ("a hundred rupees", [("100", True)]),
        ("one hundred and twenty three", [("123", True)]),
        ("one point five lakh", [("150000", True)]),
        ("five thousand five thousand", [("5000", True), ("5000", True)]),
        ("one hundred two hundred", [("102", True), ("100", True)]),
        ("double nine eight", [("99", False), ("8", False)]),
        ("triple 5", [("555", False)]),
        ("four oh seven", [("4", False), ("0", False), ("7", False)]),
        ("oh oh", [("0", False), ("0", False)]),
        ("forty one eleven", [("41", True), ("11", True)]),
        ("98765.43210", [("98765", False), ("43210", False)]),
        ("4111,1111", [("4111", False), ("1111", False)]),
        ("2 lakh 500", [("200500", True)]),
        ("oh okay", []),
        ("a cat", []),
        ("double trouble", []),
        ("and", []),
    ],
)
def test_number_groups(text: str, expected: list[tuple[str, bool]]) -> None:
    assert groups(text) == expected


def test_spoken_unit_flag() -> None:
    (group,) = [g for g in parse("pay five") if isinstance(g, NumberGroup)]
    assert group.spoken_unit
    assert group.value == Decimal(5)


def test_trailing_and_is_not_swallowed() -> None:
    parsed = parse("one hundred and")
    assert isinstance(parsed[0], NumberGroup)
    assert parsed[0].digits == "100"
    assert isinstance(parsed[1], Token)
    assert parsed[1].text == "and"


# ---- independent number-to-words reference implementations -------------------------------
def _under_100(n: int) -> list[str]:
    if n < 10:
        return [DIGIT_WORDS[n]]
    if n < 20:
        return [TEEN_WORDS[n - 10]]
    tens, unit = divmod(n, 10)
    return [TENS_WORDS[tens]] + ([DIGIT_WORDS[unit]] if unit else [])


def _under_1000(n: int) -> list[str]:
    hundreds, rest = divmod(n, 100)
    words = [DIGIT_WORDS[hundreds], "hundred"] if hundreds else []
    return words + (_under_100(rest) if rest or not hundreds else [])


def indian_words(n: int) -> str:
    if n == 0:
        return "zero"
    crore, rest = divmod(n, 10_000_000)
    lakh, rest = divmod(rest, 100_000)
    thousand, rest = divmod(rest, 1_000)
    words: list[str] = []
    for count, name in ((crore, "crore"), (lakh, "lakh"), (thousand, "thousand")):
        if count:
            words += [*_under_1000(count), name]
    if rest:
        words += _under_1000(rest)
    return " ".join(words)


def western_words(n: int) -> str:
    if n == 0:
        return "zero"
    words: list[str] = []
    for scale, name in ((1_000_000_000, "billion"), (1_000_000, "million"), (1_000, "thousand")):
        count, n = divmod(n, scale)
        if count:
            words += [*_under_1000(count), name]
    if n:
        words += _under_1000(n)
    return " ".join(words)


@given(st.integers(10, 999_99_99_999))
def test_indian_words_round_trip(n: int) -> None:
    (group,) = [g for g in parse(indian_words(n)) if isinstance(g, NumberGroup)]
    assert group.value == n


@given(st.integers(10, 999_999_999_999))
def test_western_words_round_trip(n: int) -> None:
    (group,) = [g for g in parse(western_words(n)) if isinstance(g, NumberGroup)]
    assert group.value == n


@given(st.integers(1_000, 10**12))
def test_indian_and_western_grouping_round_trip(n: int) -> None:
    western = f"{n:,}"
    s = str(n)
    head, tail = s[:-3], s[-3:]
    pairs = [head[max(0, i - 2) : i] for i in range(len(head), 0, -2)][::-1]
    indian = ",".join([*pairs, tail])
    for text in (western, indian):
        (group,) = [g for g in parse(text) if isinstance(g, NumberGroup)]
        assert group.value == n, text
