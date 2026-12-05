"""The intent classifier as a fallback: consulted only for undecided intents of the turn's speaker."""

from __future__ import annotations

from collections.abc import Mapping

import msgspec
import pytest

from tests.factories import pipeline, policy, run_call, shield
from yuguard.core.intents import IntentTagger
from yuguard.core.redaction import RedactedText
from yuguard.core.session import Pipeline
from yuguard.core.types import Detector, Speaker


class FakeScorer:
    """Returns fixed probabilities (only for texts containing ``when``, if given) and records
    every text it was asked about."""

    def __init__(self, probs: Mapping[str, float], when: str | None = None) -> None:
        self.probs = dict(probs)
        self.when = when
        self.calls: list[str] = []

    def proba(self, text: RedactedText) -> Mapping[str, float]:
        self.calls.append(str(text))
        return self.probs if self.when is None or self.when in text else {}


def _tag(text: str, speaker: Speaker, scorer: FakeScorer) -> dict[str, tuple[Detector, float]]:
    turn = IntentTagger(policy(), scorer).tag(shield(text), speaker, 1)
    return {h.intent: (h.detector, h.confidence) for h in turn.intents}


def test_classifier_adds_undecided_intents_at_or_above_threshold() -> None:
    cfg = policy().classifier
    assert cfg is not None
    scorer = FakeScorer({"PITCH": cfg.threshold, "GUARANTEE_CLAIM": cfg.threshold - 1e-6})
    hits = _tag("let me tell you about something new", Speaker.AGENT, scorer)
    assert hits == {"PITCH": (Detector.CLASSIFIER, cfg.threshold)}
    assert scorer.calls == ["let me tell you about something new"]


def test_classifier_hit_spans_the_turn_and_records_confidence() -> None:
    scorer = FakeScorer({"GUARANTEE_CLAIM": 0.876543})
    turn = IntentTagger(policy(), scorer).tag(shield("your money grows for sure"), Speaker.AGENT, 3)
    (hit,) = turn.intents
    assert (hit.start, hit.end) == (0, len(turn.text))
    assert hit.confidence == 0.8765


def test_lexicon_match_decides_the_intent() -> None:
    scorer = FakeScorer({"GUARANTEE_CLAIM": 0.99, "PITCH": 0.99})
    hits = _tag("this plan gives guaranteed returns", Speaker.AGENT, scorer)
    assert hits["GUARANTEE_CLAIM"][0] is Detector.LEXICON
    assert hits["PITCH"][0] is Detector.CLASSIFIER


def test_negated_lexicon_match_is_never_overruled() -> None:
    scorer = FakeScorer({"GUARANTEE_CLAIM": 0.99})
    assert "GUARANTEE_CLAIM" not in _tag("returns are not guaranteed", Speaker.AGENT, scorer)


def test_only_the_speakers_intents_are_added() -> None:
    every = dict.fromkeys(policy().intents, 0.99)
    agent = _tag("hmm okay", Speaker.AGENT, FakeScorer(every))
    customer = _tag("hmm okay", Speaker.CUSTOMER, FakeScorer(every))
    assert all(not i.startswith("TRIGGER_") for i in agent)
    assert set(customer) == {"TRIGGER_OPT_OUT", "TRIGGER_HUMAN", "TRIGGER_DISTRESS", "TRIGGER_DISPUTE"}


def test_empty_turn_and_fully_decided_turn_skip_the_scorer() -> None:
    scorer = FakeScorer({"PITCH": 0.99})
    assert _tag("", Speaker.AGENT, scorer) == {}
    assert scorer.calls == []
    cfg = policy().classifier
    assert cfg is not None
    one = msgspec.structs.replace(policy(), classifier=msgspec.structs.replace(cfg, intents=("PITCH",)))
    tagger = IntentTagger(one, scorer)
    tagger.tag(shield("would you like to invest in our new mutual fund"), Speaker.AGENT, 1)  # lexicon: PITCH
    assert scorer.calls == []


def test_no_classifier_section_means_no_fallback() -> None:
    scorer = FakeScorer({"PITCH": 0.99})
    lexicon_only = msgspec.structs.replace(policy(), classifier=None)
    turn = IntentTagger(lexicon_only, scorer).tag(shield("hmm okay"), Speaker.AGENT, 1)
    assert turn.intents == ()
    assert scorer.calls == []


@pytest.mark.parametrize("with_scorer", [False, True])
def test_classifier_hit_reaches_the_violation(with_scorer: bool) -> None:
    from tests.factories import disclosed  # noqa: PLC0415 - keep the factory import local to this test

    scorer = FakeScorer({"GUARANTEE_CLAIM": 0.91}, when="grows")
    pipe = Pipeline(policy(), scorer) if with_scorer else pipeline()
    result = run_call(disclosed().agent("your money grows for sure").end(), pipe)
    found = [v for v in result.summary.violations if v.rule_id == "R04_GUARANTEED_RETURN"]
    if not with_scorer:
        assert found == []
        return
    (v,) = found
    assert (v.detector, v.confidence) == (Detector.CLASSIFIER, 0.91)
