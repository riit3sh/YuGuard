"""Profile-driven rewrites must not change behaviour.

Each optimized function is compared with the implementation it replaced (copied here verbatim
as the reference) on generated words: the transcript vocabulary, PII renderings, and arbitrary
unicode, including the non-ASCII cases the fast paths hand back to the general code.
"""

from __future__ import annotations

import unicodedata

from hypothesis import given
from hypothesis import strategies as st

from tests.strategies import TRANSCRIPT_VOCAB
from yuguard.core.normalizer import (
    NUMERIC_KINDS,
    Kind,
    _normalize_general,
    classify_subtoken,
    is_numeric_subtoken,
    normalize_word,
    subtokens,
)
from yuguard.core.pii_shield import _is_run_word

TRICKY = [
    "ABCDE",
    "AbCDE",
    "ABCDEF",
    "A",
    "a",
    "OH",
    "Oh",
    "o",
    "₹500",
    "ＡＢＣＤ",
    "ＡＢｃ",
    "Ⅻ",
    "²",
    "4111-1111",
    "rs.",
    "1,50,000",
    "abc1234d",
    "e‑mail",
    "x@y.z",
    "don't",
    "-",
    ",",
    "",
    "\u200bABC",
    "ǅ",
    "ß",
    "İ",
]
words = st.one_of(
    st.sampled_from([w for item in TRANSCRIPT_VOCAB for w in item.split()] + TRICKY),
    st.text(max_size=8),
    st.text(alphabet=st.characters(codec="ascii"), max_size=8),
)


def _reference_is_run_word(raw_word: str, norm: str, subs: list[str]) -> bool:
    """The Phase 3 implementation (before the profile-driven rewrite)."""
    if not subs:
        return False
    has_alpha = any(s.isalpha() for s in subs)
    has_digit = any(s.isdigit() for s in subs)
    if has_alpha and has_digit:
        return True
    if has_alpha and not has_digit and 2 <= len(norm) <= 5 and norm.isalpha():
        shown = unicodedata.normalize("NFKC", raw_word)
        letters = [c for c in shown if c.isalpha()]
        if letters and all(c.isupper() for c in letters):
            return True
    for s in subs:
        kind = classify_subtoken(s)
        if kind in NUMERIC_KINDS:
            continue
        if kind is Kind.LETTERS and len(s) == 1:
            continue
        return False
    return True


@given(words)
def test_normalize_word_fast_path_equals_general(word: str) -> None:
    assert normalize_word(word) == _normalize_general(word)


@given(words)
def test_is_numeric_subtoken_equals_kind_check(word: str) -> None:
    for sub in [*subtokens(normalize_word(word)), word]:
        assert is_numeric_subtoken(sub) == (classify_subtoken(sub) in NUMERIC_KINDS)


@given(words)
def test_is_run_word_equals_reference(word: str) -> None:
    norm = normalize_word(word)
    subs = subtokens(norm)
    assert _is_run_word(word, norm, subs) == _reference_is_run_word(word, norm, subs)


def test_tricky_words_explicitly() -> None:
    for word in TRICKY:
        norm = normalize_word(word)
        subs = subtokens(norm)
        assert _is_run_word(word, norm, subs) == _reference_is_run_word(word, norm, subs), word
        assert normalize_word(word) == _normalize_general(word), word
