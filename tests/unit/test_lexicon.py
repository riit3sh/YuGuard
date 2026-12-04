"""Tokenizer, phrase/co-occurrence matching and negation scope."""

from __future__ import annotations

import pytest

from tests.factories import policy
from yuguard.core.lexicon import RSQUO, Match, PhraseMatcher, TokenView, is_negated, phrase_tokens
from yuguard.core.policy import CooccurSpec

COOCCUR = CooccurSpec(anchors=frozenset({"guaranteed"}), targets=frozenset({"returns"}), window=4)


def _matcher() -> PhraseMatcher:
    m = PhraseMatcher()
    m.add_phrases("CLAIM", ["risk free", "no risk"])
    m.add_phrases("ACK", ["transfer you", "will not call you again"])
    m.add_cooccur("CLAIM", [COOCCUR])
    return m


def _labels(text: str) -> list[str]:
    view = TokenView.of(text)
    return [m.label for m in _matcher().find(view) if not is_negated(view, m, policy().negation)]


def test_tokens_keep_placeholders_numbers_apostrophes_and_boundaries() -> None:
    view = TokenView.of(f"card [CARD], pay 45000.50 now. don{RSQUO}t")
    assert view.words == ("card", "[CARD]", ",", "pay", "45000.50", "now", ".", "don't")
    assert view.boundary == (False, False, True, False, False, False, True, False)
    assert view.index_at(view.starts[4] + 2) == 4
    assert view.index_at(10_000) is None


def test_phrase_tokens_matches_text_tokens() -> None:
    assert phrase_tokens(f"Can{RSQUO}t  Lose!") == ("can't", "lose")
    assert phrase_tokens("risk-free") == ("risk", "free")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("it is risk free", ["CLAIM"]),
        ("it is risk-free", ["CLAIM"]),
        ("there is no risk", ["CLAIM"]),  # "no" is part of the phrase, not a negator of it
        ("it is not risk free", []),
        ("guaranteed returns for you", ["CLAIM"]),
        ("returns are guaranteed", ["CLAIM"]),
        ("returns are not guaranteed", []),  # negator between anchor and target
        ("there are no guaranteed returns", []),  # negator before
        ("returns guaranteed nahi hain", []),  # Hinglish negator after
        ("no, returns are guaranteed", ["CLAIM"]),  # boundary stops the negation window
        ("returns. guaranteed", []),  # co-occurrence never crosses a boundary
        ("guaranteed that our staff will help with returns", []),  # target outside the window
        ("i will transfer you", ["ACK"]),
        ("i cannot transfer you", []),
        ("we will not call you again", ["ACK"]),  # inner "not" belongs to the phrase
    ],
)
def test_matching_and_negation(text: str, expected: list[str]) -> None:
    assert _labels(text) == expected


def test_longest_phrase_first_and_dedupe() -> None:
    m = PhraseMatcher()
    m.add_phrases("A", ["pay", "pay now"])
    m.add_phrases("A", ["pay now"])  # same phrase twice collapses to one match
    found = m.find(TokenView.of("pay now"))
    assert found == [Match("A", 0, 0), Match("A", 0, 1)]
