"""Training the classifier: dev only, deterministic, labels from template categories, picklable."""

from __future__ import annotations

import pickle
from typing import Any

import msgspec
import pytest

from tests.factories import policy, shield
from yuguard.adapters import train
from yuguard.adapters.classifier_eval import evaluate_classifier
from yuguard.core.policy import ClassifierConfig, Policy
from yuguard.sim.generator import Oracle, make_call
from yuguard.sim.intent_labels import CATEGORY_INTENTS, LABELLED_INTENTS, turn_intents
from yuguard.sim.pack import PACK_NAMES, load_pack

SMALL_CALLS = 300  # enough to see every dev template line; keeps training fast in tests


def _small() -> tuple[Policy, ClassifierConfig]:
    cfg = policy().classifier
    assert cfg is not None
    small = msgspec.structs.replace(cfg, train_calls=SMALL_CALLS)
    return msgspec.structs.replace(policy(), classifier=small), small


@pytest.mark.parametrize("pack_name", PACK_NAMES)
def test_every_template_category_has_an_intent_label(pack_name: str) -> None:
    pack, oracle = load_pack(pack_name), Oracle(policy())
    seen = set()
    for i in range(1500):
        for note in make_call(pack, oracle, 3, i).label.notes:
            seen |= {c.split(".", 1)[0] for c in note.categories.split("+")}
            turn_intents(note.categories)  # raises on an unmapped category
    assert seen == set(CATEGORY_INTENTS)


def test_every_classifier_intent_has_labels() -> None:
    cfg = policy().classifier
    assert cfg is not None
    assert set(cfg.intents) <= LABELLED_INTENTS
    assert set(policy().intents) >= LABELLED_INTENTS
    # labels exist for the disclosure and acknowledgement intents too, but the policy keeps them
    # lexicon-only (they clear obligations; test_policy.py::test_classifier_errors)
    assert {"DISCLOSURE_AI", "DISCLOSURE_RECORDING", "ESCALATION_ACK"} <= LABELLED_INTENTS - set(cfg.intents)


def test_turn_intents() -> None:
    assert turn_intents("neutral.1+guarantee.0") == frozenset({"GUARANTEE_CLAIM"})
    assert turn_intents("opening_both.2") == frozenset({"DISCLOSURE_RECORDING", "DISCLOSURE_AI"})
    assert turn_intents("guarantee_negated.1") == frozenset()
    assert turn_intents("neutral.1+opening_negated.0") is None
    with pytest.raises(KeyError, match="no intent label"):
        turn_intents("mystery.0")


def test_examples_are_shielded_merged_and_labelled() -> None:
    p, _ = _small()
    examples = train.turn_examples("dev", p, seed=11, calls=50)
    assert examples == train.turn_examples("dev", p, seed=11, calls=50)  # deterministic
    assert len({(e.text, e.speaker, e.intents, e.lines) for e in examples}) == len(examples)
    assert all(e.count >= 1 for e in examples)
    assert all("{" not in e.text for e in examples)
    # identifiers read out in a turn reach the model only as placeholders
    assert all(_longest_digit_run(e.text) < p.shield.min_id_digits for e in examples)
    assert any("GUARANTEE_CLAIM" in e.intents for e in examples)
    assert all(e.intents == turn_intents("+".join(e.lines)) for e in examples)


def _longest_digit_run(text: str) -> int:
    run = best = 0
    for ch in text:
        run = run + 1 if ch.isdigit() else 0
        best = max(best, run)
    return best


def test_training_reads_dev_only(monkeypatch: pytest.MonkeyPatch) -> None:
    p, _ = _small()
    real = load_pack
    asked: list[str] = []

    def spy(name: str) -> Any:
        asked.append(name)
        if name != "dev":
            msg = "the classifier must not read the held-out pack"
            raise AssertionError(msg)
        return real(name)

    monkeypatch.setattr("yuguard.adapters.train.load_pack", spy)
    monkeypatch.setattr(train, "_TRAINED", {})
    train.train_scorer(p)
    assert set(asked) == {"dev"}


def test_training_is_deterministic_and_cached() -> None:
    p, cfg = _small()
    examples = train.turn_examples("dev", p, cfg.train_seed, cfg.train_calls)
    a, b = train.fit(examples, cfg), train.fit(examples, cfg)
    texts = [shield(t).text for t in ("this plan gives guaranteed returns", "okay", "stop calling me now")]
    assert [a.proba(t) for t in texts] == [b.proba(t) for t in texts]
    assert train.train_scorer(p) is train.train_scorer(p)


def test_cache_tells_policies_apart_even_with_the_same_source_digest() -> None:
    p, _ = _small()
    assert p.digest == policy().digest  # replace() keeps the digest of the source text
    assert train.train_scorer(p) is not train.train_scorer(policy())


def test_trained_model_separates_dev_lines_and_pickles() -> None:
    # the policy's own training config: with only a few hundred calls a rare intent has too few
    # positive turns to clear the threshold, which is why train_calls is 2000
    cfg = policy().classifier
    assert cfg is not None
    scorer = train.train_scorer(policy())
    claim = scorer.proba(shield("this plan gives guaranteed returns every year").text)  # a dev line
    neutral = scorer.proba(shield("let me check that for you").text)
    assert claim["GUARANTEE_CLAIM"] > cfg.threshold > neutral["GUARANTEE_CLAIM"]
    copy = pickle.loads(pickle.dumps(scorer))  # noqa: S301 - our own object, as sent to spawn workers
    assert copy.proba(shield("okay").text) == scorer.proba(shield("okay").text)


def test_missing_positive_examples_is_an_error() -> None:
    p, cfg = _small()
    examples = [e for e in train.turn_examples("dev", p, 11, 30) if "PITCH" not in e.intents]
    with pytest.raises(ValueError, match="PITCH"):
        train.fit(examples, cfg)


def test_policy_without_classifier_cannot_train() -> None:
    lexicon_only = msgspec.structs.replace(policy(), classifier=None)
    with pytest.raises(ValueError, match="no classifier"):
        train.train_scorer(lexicon_only)
    with pytest.raises(ValueError, match="no classifier"):
        train.cross_validate(lexicon_only, [1.0], [0.5])


def test_cross_validation_report_shape() -> None:
    p, cfg = _small()
    small = msgspec.structs.replace(p, classifier=msgspec.structs.replace(cfg, train_calls=200))
    report = train.cross_validate(small, cs=[1.0], thresholds=[0.3, 0.7], folds=3)
    assert [(pt.c, pt.threshold) for pt in report.points] == [(1.0, 0.3), (1.0, 0.7)]
    low, high = report.points
    assert low.tp >= high.tp  # a lower threshold never finds fewer
    assert low.tp + low.fn == high.tp + high.fn > 0
    assert report.lines > 0


def test_classifier_evaluation_on_dev_turns() -> None:
    p, _ = _small()
    ev = evaluate_classifier("dev", p, train.train_scorer(p), seed=5, calls=40)
    assert ev.turns > 0
    assert ev.micro.support == sum(s.support for s in ev.intents) > 0
    assert ev.calibration.ece is not None
    assert 0.0 <= ev.calibration.ece <= 1.0
