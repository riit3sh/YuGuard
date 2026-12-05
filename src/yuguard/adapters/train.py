"""Trains the intent classifier fallback (scikit-learn) on simulated *dev* calls only.

Training set: the turns of ``train_calls`` simulated dev calls (seed ``train_seed``). Each turn's
text goes through the PII shield exactly as at audit time, so the model only ever sees shielded
text, and is labelled with the intents its template categories express
(``yuguard.sim.intent_labels``), never with lexicon output. Identical (text, intents) turns are
merged into one example weighted by their count. The held-out pack is never read here.

Model: TF-IDF of character n-grams within word boundaries (``char_wb``, sublinear tf) and one
L2-regularised logistic regression per intent (liblinear, fixed random_state): deterministic.
scikit-learn fits it; the guard scores with ``compile_scorer``'s pure ``LinearCharScorer`` (the
exported weights, equal within 1e-9), because scikit-learn's per-call input validation made
scoring one turn cost milliseconds (docs/PERF.md).

``cross_validate`` is the dev-only evidence for the policy's threshold and C: template lines are
split into folds, and each fold's turns are scored by a model trained without any of its lines,
which imitates phrasing the model has never seen.
"""

from __future__ import annotations

import hashlib
import math
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from typing import Any, Final

import msgspec
import numpy as np

from yuguard.adapters.manifest import Manifest
from yuguard.core.pii_shield import shield_text
from yuguard.core.policy import ClassifierConfig, Policy
from yuguard.core.redaction import RawText, RedactedText
from yuguard.core.scoring import LinearCharScorer
from yuguard.core.types import Speaker
from yuguard.eval.metrics import ratios
from yuguard.sim.generator import Oracle, WireUtterance, make_call
from yuguard.sim.intent_labels import turn_intents
from yuguard.sim.pack import load_pack

TRAIN_PACK: Final = "dev"  # the classifier never trains on the held-out pack
_RANDOM_STATE: Final = 0


class TurnExample(msgspec.Struct, frozen=True, kw_only=True):
    text: RedactedText  # shielded turn text: the model never sees anything else
    speaker: Speaker
    intents: frozenset[str]  # what the turn's template lines express
    lines: tuple[str, ...]  # its template lines ("guarantee.2"), for grouped cross-validation
    count: int  # identical turns merged


def turn_examples(pack_name: str, policy: Policy, seed: int, calls: int) -> list[TurnExample]:
    """Labelled, shielded turns of ``calls`` simulated calls; turns with an unlabelled line are left out."""
    pack, oracle = load_pack(pack_name), Oracle(policy)
    raw: Counter[tuple[str, str, str]] = Counter()  # (raw text, speaker, categories) -> turns
    for index in range(calls):
        call = make_call(pack, oracle, seed, index)
        chunks: dict[int, list[str]] = defaultdict(list)
        for frame in call.frames:
            if isinstance(frame, WireUtterance):
                chunks[frame.turn].append(frame.text)
        for note in call.label.notes:
            raw["".join(chunks[note.turn]), note.speaker, note.categories] += 1
    shielded: dict[str, RedactedText] = {}
    merged: Counter[tuple[RedactedText, str, frozenset[str], tuple[str, ...]]] = Counter()
    for (text, speaker, categories), n in raw.items():
        intents = turn_intents(categories)
        if intents is None:
            continue
        if text not in shielded:
            shielded[text] = shield_text(RawText(text), policy.shield).text
        merged[shielded[text], speaker, intents, tuple(categories.split("+"))] += n
    return [
        TurnExample(text=text, speaker=Speaker(speaker), intents=intents, lines=lines, count=n)
        for (text, speaker, intents, lines), n in sorted(merged.items(), key=lambda kv: _example_key(kv[0]))
    ]


def _example_key(
    key: tuple[RedactedText, str, frozenset[str], tuple[str, ...]],
) -> tuple[str, str, tuple[str, ...], tuple[str, ...]]:
    text, speaker, intents, lines = key
    return str(text), speaker, tuple(sorted(intents)), lines


class SklearnScorer:
    """``IntentScorer`` backed by scikit-learn: the fitted vectorizer and one model per intent."""

    def __init__(self, vectorizer: Any, models: Mapping[str, Any]) -> None:
        self.vectorizer = vectorizer
        self.models = dict(models)

    @property
    def intents(self) -> tuple[str, ...]:
        return tuple(self.models)

    def proba(self, text: RedactedText) -> dict[str, float]:
        x = self.vectorizer.transform([str(text)])
        return {intent: float(model.predict_proba(x)[0, 1]) for intent, model in self.models.items()}


# The vectorizer settings LinearCharScorer reproduces; compile_scorer refuses anything else.
_COMPILABLE: Final[Mapping[str, object]] = {
    "analyzer": "char_wb",
    "lowercase": True,
    "preprocessor": None,
    "strip_accents": None,
    "binary": False,
    "use_idf": True,
    "sublinear_tf": True,
    "norm": "l2",
}


def compile_scorer(scorer: SklearnScorer) -> LinearCharScorer:
    """The same model as a pure ``LinearCharScorer``: exported vocabulary, idf and coefficients."""
    params = scorer.vectorizer.get_params()
    wrong = sorted(k for k, v in _COMPILABLE.items() if params[k] != v)
    if wrong:
        msg = f"cannot compile a vectorizer with these settings changed: {', '.join(wrong)}"
        raise ValueError(msg)
    for intent, model in scorer.models.items():
        if [bool(c) for c in model.classes_] != [False, True]:
            msg = f"{intent}: expected classes [False, True], got {list(model.classes_)}"
            raise ValueError(msg)
    ngram_min, ngram_max = scorer.vectorizer.ngram_range
    return LinearCharScorer(
        intents=scorer.intents,
        ngram_min=int(ngram_min),
        ngram_max=int(ngram_max),
        vocabulary={gram: int(col) for gram, col in scorer.vectorizer.vocabulary_.items()},
        idf=scorer.vectorizer.idf_,
        coef=np.vstack([m.coef_[0] for m in scorer.models.values()]),
        intercepts=[float(m.intercept_[0]) for m in scorer.models.values()],
    )


def fit(examples: Sequence[TurnExample], cfg: ClassifierConfig) -> SklearnScorer:
    from sklearn.feature_extraction.text import TfidfVectorizer  # noqa: PLC0415 - heavy import, adapters only
    from sklearn.linear_model import LogisticRegression  # noqa: PLC0415

    merged: Counter[tuple[str, frozenset[str]]] = Counter()
    for e in examples:
        merged[str(e.text), e.intents] += e.count
    keys = sorted(merged, key=lambda k: (k[0], tuple(sorted(k[1]))))
    texts = [text for text, _ in keys]
    weights = np.array([merged[k] for k in keys], dtype=np.float64)
    vectorizer = TfidfVectorizer(
        analyzer="char_wb", ngram_range=(cfg.ngram_min, cfg.ngram_max), sublinear_tf=True, lowercase=True
    )
    x = vectorizer.fit_transform(texts)
    models: dict[str, Any] = {}
    for intent in cfg.intents:
        y = np.array([intent in intents for _, intents in keys])
        if y.all() or not y.any():
            msg = f"classifier: training turns need examples with and without {intent}"
            raise ValueError(msg)
        model = LogisticRegression(C=cfg.c, solver="liblinear", random_state=_RANDOM_STATE, max_iter=1000)
        models[intent] = model.fit(x, y, sample_weight=weights)
    return SklearnScorer(vectorizer, models)


_TRAINED: dict[str, LinearCharScorer] = {}


def _policy_key(policy: Policy) -> str:
    # The whole parsed policy, not ``policy.digest``: the digest hashes the source text and is
    # carried over unchanged by ``msgspec.structs.replace`` (AI_LOG #26). The key only has to hold
    # within this process: equal keys mean equal policies; two equal policies whose sets happen to
    # iterate differently would only be trained twice, never share a wrong model.
    return hashlib.sha256(msgspec.json.encode(policy)).hexdigest()


def train_scorer(policy: Policy) -> LinearCharScorer:
    """The policy's classifier trained on dev turns (once per policy content and process), compiled
    to a ``LinearCharScorer`` (equal to scikit-learn's probabilities within 1e-9, much faster)."""
    cfg = policy.classifier
    if cfg is None:
        msg = "the policy has no classifier section"
        raise ValueError(msg)
    key = _policy_key(policy)
    scorer = _TRAINED.get(key)
    if scorer is None:
        examples = turn_examples(TRAIN_PACK, policy, cfg.train_seed, cfg.train_calls)
        scorer = _TRAINED[key] = compile_scorer(fit(examples, cfg))
    return scorer


# ---- dev-only cross-validation (evidence for threshold and C) ------------------------------------
class CvPoint(msgspec.Struct, frozen=True, kw_only=True):
    c: float
    threshold: float
    tp: int
    fp: int
    fn: int
    precision: float | None
    recall: float | None
    f1: float | None


class CvReport(msgspec.Struct, frozen=True, kw_only=True):
    pack: str
    train_calls: int
    train_seed: int
    folds: int
    lines: int  # distinct template lines, split round-robin into folds
    unit: str
    points: tuple[CvPoint, ...]


class CvRun(msgspec.Struct, frozen=True, kw_only=True):
    """What ``yuguard classifier-cv`` writes: the report plus the commit and policy it describes."""

    manifest: Manifest
    policy_file: str
    policy_digest: str
    cv: CvReport


def scoped_intents(policy: Policy, cfg: ClassifierConfig, speaker: Speaker) -> tuple[str, ...]:
    return tuple(i for i in cfg.intents if policy.intents[i].speaker in ("any", speaker.value))


def cross_validate(
    policy: Policy, cs: Sequence[float], thresholds: Sequence[float], folds: int = 5
) -> CvReport:
    """Leave-template-lines-out cross-validation on dev turns (counts weighted by turn frequency)."""
    cfg = policy.classifier
    if cfg is None:
        msg = "the policy has no classifier section"
        raise ValueError(msg)
    examples = turn_examples(TRAIN_PACK, policy, cfg.train_seed, cfg.train_calls)
    lines = sorted({line for e in examples for line in e.lines})
    fold_of = {line: k % folds for k, line in enumerate(lines)}
    counts = {(c, t): [0, 0, 0] for c in cs for t in thresholds}
    for fold in range(folds):
        held = [e for e in examples if any(fold_of[line] == fold for line in e.lines)]
        kept = [e for e in examples if all(fold_of[line] != fold for line in e.lines)]
        for c in cs:
            scorer = compile_scorer(fit(kept, msgspec.structs.replace(cfg, c=c)))
            for e in held:
                probs = scorer.proba(e.text)
                for intent in scoped_intents(policy, cfg, e.speaker):
                    truth = intent in e.intents
                    for t in thresholds:
                        predicted = probs[intent] >= t
                        row = counts[c, t]
                        if predicted and truth:
                            row[0] += e.count
                        elif predicted:
                            row[1] += e.count
                        elif truth:
                            row[2] += e.count
    points = []
    for (c, t), (tp, fp, fn) in counts.items():
        precision, recall, f1 = ratios(tp, fp, fn)
        points.append(
            CvPoint(
                c=c, threshold=t, tp=tp, fp=fp, fn=fn, precision=_r(precision), recall=_r(recall), f1=_r(f1)
            )
        )
    return CvReport(
        pack=TRAIN_PACK,
        train_calls=cfg.train_calls,
        train_seed=cfg.train_seed,
        folds=folds,
        lines=len(lines),
        unit="(turn, intent) for the speaker's classifier intents, weighted by turn count",
        points=tuple(points),
    )


def _r(value: float | None) -> float | None:
    return None if value is None or math.isnan(value) else round(value, 4)
