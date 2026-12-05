"""LinearCharScorer reproduces scikit-learn: same n-grams, probabilities within 1e-9."""

from __future__ import annotations

from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests.factories import policy, shield
from yuguard.adapters import train
from yuguard.core.redaction import RedactedText
from yuguard.core.scoring import LinearCharScorer, char_wb_ngrams

TOLERANCE = 1e-9
Models = tuple[train.SklearnScorer, LinearCharScorer]

# space, tab, newline, carriage return, vertical tab, form feed, no-break space, em space,
# ideographic space: every one splits words in str.split() and in scikit-learn.
WHITESPACE = [chr(c) for c in (0x20, 0x09, 0x0A, 0x0D, 0x0B, 0x0C, 0xA0, 0x2003, 0x3000)]
# Letters, digits, punctuation, whitespace, combining marks, Devanagari, emoji.
ANY_TEXT = st.text(
    st.characters(codec="utf-8") | st.sampled_from(WHITESPACE),  # utf-8: no surrogates
    max_size=80,
)


@pytest.fixture(scope="module")
def models() -> Models:
    p = policy()
    cfg = p.classifier
    assert cfg is not None
    reference = train.fit(train.turn_examples("dev", p, cfg.train_seed, cfg.train_calls), cfg)
    return reference, train.compile_scorer(reference)


def _gap(models: Models, text: RedactedText) -> float:
    reference, compiled = models
    want, got = reference.proba(text), compiled.proba(text)
    assert list(got) == list(want)
    return max(abs(got[i] - want[i]) for i in want)


def _sklearn_analyzer() -> Any:
    from sklearn.feature_extraction.text import TfidfVectorizer  # noqa: PLC0415 - the reference

    return TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), lowercase=True).build_analyzer()


SKLEARN_ANALYZER = _sklearn_analyzer()


@given(ANY_TEXT)
def test_ngrams_equal_sklearns_analyzer(text: str) -> None:
    assert char_wb_ngrams(text, 2, 5) == SKLEARN_ANALYZER(text)


@pytest.mark.parametrize("pack", ["dev", "heldout"])
def test_probabilities_match_on_every_simulated_turn(models: Models, pack: str) -> None:
    examples = train.turn_examples(pack, policy(), seed=99, calls=400)
    assert len(examples) > 100
    assert max(_gap(models, e.text) for e in examples) <= TOLERANCE


@given(ANY_TEXT)
def test_probabilities_match_on_any_shielded_text(models: Models, text: str) -> None:
    assert _gap(models, shield(text).text) <= TOLERANCE


@pytest.mark.parametrize(
    "text",
    ["", "   ", "a", "ok", "zzzzqqqxxj", "[CARD]", "x" * 300, "guarantee " * 50, "रिटर्न पक्का है"],
)
def test_probabilities_match_on_edge_cases(models: Models, text: str) -> None:
    assert _gap(models, shield(text).text) <= TOLERANCE


def test_unknown_text_scores_only_the_intercepts(models: Models) -> None:
    _, compiled = models
    cyrillic = "".join(map(chr, range(0x0430, 0x0436)))  # never in the (English, Hinglish) training turns
    assert compiled.decision(f"{cyrillic} {cyrillic}") == compiled.decision("")


def test_compile_refuses_settings_it_does_not_reproduce(models: Models) -> None:
    reference, _ = models
    vectorizer = reference.vectorizer
    try:
        vectorizer.set_params(sublinear_tf=False)
        with pytest.raises(ValueError, match="sublinear_tf"):
            train.compile_scorer(reference)
    finally:
        vectorizer.set_params(sublinear_tf=True)


def test_constructor_checks_shapes() -> None:
    good: dict[str, Any] = {
        "intents": ("A",),
        "ngram_min": 2,
        "ngram_max": 3,
        "vocabulary": {" a": 0, "a ": 1},
        "idf": [1.0, 2.0],
        "coef": [[0.5, -0.5]],
        "intercepts": [0.1],
    }
    LinearCharScorer(**good)
    for key, bad in [
        ("idf", [1.0]),
        ("coef", [[0.5]]),
        ("intercepts", [0.1, 0.2]),
        ("vocabulary", {" a": 0, "a ": 2}),
        ("ngram_min", 4),
    ]:
        with pytest.raises(ValueError, match="LinearCharScorer"):
            LinearCharScorer(**{**good, key: bad})
