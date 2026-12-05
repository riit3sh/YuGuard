"""Versioned policy: typed structure, parsing and validation (pure; the adapter reads the file).

``parse_policy`` checks structure (unknown keys and wrong types are errors) and cross-field
consistency (time zone exists, thresholds are positive, intents referenced by the escalation
config exist, rule ids are unique). Rule-specific parameters are validated when the rule set is
built (``yuguard.core.rules.registry.build_rules``), because each rule owns its parameter type.
"""

from __future__ import annotations

import hashlib
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import msgspec
import yaml

from yuguard.core.breaker import BreakerConfig, check_config
from yuguard.core.lexicon import phrase_tokens
from yuguard.core.types import CallType, Decision, Severity, ShieldConfig

SpeakerScope = Literal["agent", "customer", "any"]


class PolicyError(ValueError):
    """The policy document is invalid. The message names the offending field."""


class NegationConfig(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    before: frozenset[str]
    after: frozenset[str]
    window_before: int
    window_after: int


class CooccurSpec(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    anchors: frozenset[str]
    targets: frozenset[str]
    window: int


class IntentSpec(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    speaker: SpeakerScope
    negatable: bool
    phrases: tuple[str, ...] = ()
    cooccur: tuple[CooccurSpec, ...] = ()


class EscalationConfig(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    trigger_intents: tuple[str, ...]
    ack_intents: tuple[str, ...]


class AuditConfig(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    evidence_context_words: int


class StreamConfig(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    max_pending_frames: int  # per call: out-of-order frames held back before a gap is skipped


class ClassifierConfig(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """Intent classifier fallback. Core uses ``intents`` and ``threshold``; the training adapter
    uses the rest (the model is trained on simulated dev calls only)."""

    intents: tuple[str, ...]  # intents the classifier may add when the lexicon found nothing for them
    threshold: float  # add an intent when its probability is at least this
    ngram_min: int  # character n-gram range (within word boundaries)
    ngram_max: int
    c: float  # inverse L2 regularisation strength of each intent's logistic regression
    train_calls: int  # simulated dev calls whose turns are the training set
    train_seed: int


class RuleSpec(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    id: str
    tier: Literal["must", "should"]
    severity: Severity
    decision: Decision
    applies_to: frozenset[CallType]
    source: str
    params: dict[str, Any] = msgspec.field(default_factory=dict)
    enabled: bool = True


class Policy(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    schema_version: Literal[1]
    version: str
    default_tz: str
    shield: ShieldConfig
    negation: NegationConfig
    intents: dict[str, IntentSpec]
    escalation: EscalationConfig
    audit: AuditConfig
    stream: StreamConfig
    rules: tuple[RuleSpec, ...]
    breaker: BreakerConfig | None = None  # per-agent-version circuit breaker (absent in v1)
    classifier: ClassifierConfig | None = None  # intent classifier fallback (absent in v1)
    digest: str = ""  # sha256 of the source text, filled in by parse_policy


def parse_policy(text: str) -> Policy:
    """Parse and validate a policy document. Raises PolicyError with a readable message."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        msg = f"policy is not valid YAML: {exc}"
        raise PolicyError(msg) from exc
    if not isinstance(data, dict):
        msg = "policy must be a mapping at the top level"
        raise PolicyError(msg)
    try:
        policy = msgspec.convert(data, Policy)
    except msgspec.ValidationError as exc:
        msg = f"policy structure: {exc}"
        raise PolicyError(msg) from exc
    _validate(policy)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return msgspec.structs.replace(policy, digest=digest)


def _validate(policy: Policy) -> None:
    problems = [
        *_check_tz(policy.default_tz),
        *_check_shield(policy.shield),
        *_check_negation(policy.negation),
        *_check_intents(policy.intents),
        *_check_escalation(policy),
        *_check_rules(policy.rules),
        *_check_breaker(policy),
        *_check_classifier(policy),
    ]
    if policy.audit.evidence_context_words < 0:
        problems.append("audit.evidence_context_words: must be >= 0")
    if policy.stream.max_pending_frames < 1:
        problems.append("stream.max_pending_frames: must be >= 1")
    if problems:
        raise PolicyError("; ".join(problems))


def _check_tz(name: str) -> list[str]:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return [f"default_tz: unknown time zone {name!r}"]
    return []


def _check_shield(sh: ShieldConfig) -> list[str]:
    problems = [
        f"shield.{name}: must be >= 1"
        for name in (
            "min_id_digits",
            "min_secret_digits",
            "max_quantity_digits",
            "max_run_words",
            "max_word_chars",
        )
        if getattr(sh, name) < 1
    ]
    if sh.min_secret_digits > sh.min_id_digits:
        problems.append("shield.min_secret_digits: must not exceed min_id_digits")
    if sh.secret_cue_window < 0:
        problems.append("shield.secret_cue_window: must be >= 0")
    return problems


def _single_words(where: str, words: frozenset[str]) -> list[str]:
    return [f"{where}: {w!r} must be a single word" for w in sorted(words) if len(phrase_tokens(w)) != 1]


def _check_negation(neg: NegationConfig) -> list[str]:
    problems = _single_words("negation", neg.before | neg.after)
    if neg.window_before < 0 or neg.window_after < 0:
        problems.append("negation: windows must be >= 0")
    return problems


def _check_intents(intents: dict[str, IntentSpec]) -> list[str]:
    problems: list[str] = []
    for name, spec in sorted(intents.items()):
        where = f"intents.{name}"
        if not spec.phrases and not spec.cooccur:
            problems.append(f"{where}: needs phrases or cooccur")
        problems += [f"{where}: phrase {p!r} has no words" for p in spec.phrases if not phrase_tokens(p)]
        if len({phrase_tokens(p) for p in spec.phrases}) != len(spec.phrases):
            problems.append(f"{where}: duplicate phrases (after tokenization)")
        for co in spec.cooccur:
            if co.window < 1:
                problems.append(f"{where}: cooccur window must be >= 1")
            problems += _single_words(f"{where}.cooccur", co.anchors | co.targets)
    return problems


def _check_escalation(policy: Policy) -> list[str]:
    names = (*policy.escalation.trigger_intents, *policy.escalation.ack_intents)
    return [f"escalation: unknown intent {n!r}" for n in names if n not in policy.intents]


def _check_breaker(policy: Policy) -> list[str]:
    if policy.breaker is None:
        return []
    known = {r.id for r in policy.rules}
    unknown = sorted(policy.breaker.count_rules - known)
    return [*check_config(policy.breaker), *(f"breaker.count_rules: unknown rule {r!r}" for r in unknown)]


def _check_classifier(policy: Policy) -> list[str]:
    clf = policy.classifier
    if clf is None:
        return []
    problems = [f"classifier.intents: unknown intent {i!r}" for i in clf.intents if i not in policy.intents]
    if not clf.intents:
        problems.append("classifier.intents: must not be empty")
    if len(set(clf.intents)) != len(clf.intents):
        problems.append("classifier.intents: duplicates")
    # Fail-closed, as for redaction: a classifier false positive on an intent that *clears* an
    # obligation (a required disclosure, an escalation acknowledgement) would hide a violation,
    # so only the lexicon may decide those. Intents that raise a finding may err towards a flag.
    clearing = set(policy.escalation.ack_intents)
    for rule in policy.rules:
        clearing.update(rule.params.get("required_intents", ()))
    problems.extend(
        f"classifier.intents: {i!r} clears an obligation (escalation ack or a rule's required_intents);"
        " only the lexicon may decide it"
        for i in clf.intents
        if i in clearing
    )
    if not 0.0 < clf.threshold < 1.0:
        problems.append("classifier.threshold: must be in (0, 1)")
    if not 1 <= clf.ngram_min <= clf.ngram_max:
        problems.append("classifier.ngram_min/ngram_max: need 1 <= ngram_min <= ngram_max")
    if clf.c <= 0:
        problems.append("classifier.c: must be > 0")
    if clf.train_calls < 1:
        problems.append("classifier.train_calls: must be >= 1")
    return problems


def _check_rules(rules: tuple[RuleSpec, ...]) -> list[str]:
    ids = [r.id for r in rules]
    problems = [f"rules: duplicate id {dup!r}" for dup in sorted({i for i in ids if ids.count(i) > 1})]
    for rule in rules:
        if not rule.applies_to:
            problems.append(f"rules.{rule.id}: applies_to is empty")
        if not rule.source.strip():
            problems.append(f"rules.{rule.id}: source is empty")
    return problems
