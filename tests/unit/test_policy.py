"""Policy parsing and validation: v1 to v4 load; each differs from the one before only where
its header says; every class of mistake is reported by name."""

from __future__ import annotations

import copy
import hashlib
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.factories import policy
from yuguard.adapters.policy_files import default_policy_path, load_policy
from yuguard.core.policy import PolicyError, parse_policy
from yuguard.core.rules import build_rules, registered_ids

POLICY_TEXT = default_policy_path().read_text(encoding="utf-8")
POLICIES_DIR = default_policy_path().parent
# sha256 of policies/v1.yaml recorded at the lexicon freeze (docs/EVAL.md). v1 must never change.
V1_FROZEN_SHA256 = "8fab8c2a3c687cfe6ed4139098d7261f962df1bf015f13d2798c103b027990d2"


def _default() -> dict[str, Any]:
    data = yaml.safe_load(POLICY_TEXT)
    assert isinstance(data, dict)
    return copy.deepcopy(data)


def _yaml(name: str) -> dict[str, Any]:
    data = yaml.safe_load((POLICIES_DIR / name).read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _rule(data: dict[str, Any], rule_id: str) -> dict[str, Any]:
    rule = next(r for r in data["rules"] if r["id"] == rule_id)
    assert isinstance(rule, dict)
    return rule


def _expect_error(data: dict[str, Any], fragment: str) -> None:
    with pytest.raises(PolicyError, match=fragment):
        build_rules(parse_policy(yaml.safe_dump(data)))


@pytest.mark.parametrize("name", ["v1.yaml", "v2.yaml", "v3.yaml", "v4.yaml"])
def test_policy_loads_and_every_rule_is_registered(name: str) -> None:
    p = load_policy(POLICIES_DIR / name)
    assert p.version == Path(name).stem
    assert len(p.digest) == 64
    assert {r.id for r in p.rules} <= registered_ids()
    assert len(build_rules(p)) == len(p.rules)


def test_default_policy_is_v4() -> None:
    assert policy().version == "v4"
    assert policy().breaker is not None
    assert policy().classifier is not None


def test_v1_is_unchanged_since_the_lexicon_freeze() -> None:
    v1 = (POLICIES_DIR / "v1.yaml").read_bytes()
    assert hashlib.sha256(v1).hexdigest() == V1_FROZEN_SHA256
    assert load_policy(POLICIES_DIR / "v1.yaml").breaker is None


def test_v2_differs_from_v1_only_where_its_header_says() -> None:
    v1, v2 = _yaml("v1.yaml"), _yaml("v2.yaml")
    assert (v1.pop("version"), v2.pop("version")) == ("v1", "v2")
    breaker = v2.pop("breaker")  # change 1
    assert set(breaker) == {"count_rules", "threshold", "z", "window_calls", "min_calls", "cooldown_minutes"}
    classifier = v2.pop("classifier")  # change 3
    assert set(classifier) == {
        *("intents", "threshold", "ngram_min", "ngram_max", "c", "train_calls", "train_seed"),
    }
    cues_v1, cues_v2 = v1["shield"].pop("secret_cue_words"), v2["shield"].pop("secret_cue_words")
    assert cues_v2 == [*cues_v1, "code"]  # change 2
    assert v2 == v1  # everything else (intent lexicon, negation, rules, thresholds): identical


def test_v3_differs_from_v2_only_in_the_intent_lexicon() -> None:
    v2, v3 = _yaml("v2.yaml"), _yaml("v3.yaml")
    assert (v2.pop("version"), v3.pop("version")) == ("v2", "v3")
    intents_v2, intents_v3 = v2.pop("intents"), v3.pop("intents")  # change 4
    assert v3 == v2  # shield, negation, escalation, rules, breaker, classifier: identical
    assert set(intents_v3) == set(intents_v2)
    for name, spec in intents_v2.items():
        new = intents_v3[name]
        assert (new["speaker"], new["negatable"]) == (spec["speaker"], spec["negatable"]), name
        assert set(spec["phrases"]) <= set(new["phrases"]), name  # v3 only adds phrases


def test_v4_differs_from_v3_only_where_its_header_says() -> None:
    v3, v4 = _yaml("v3.yaml"), _yaml("v4.yaml")
    assert (v3.pop("version"), v4.pop("version")) == ("v3", "v4")
    intents_v3, intents_v4 = v3.pop("intents"), v4.pop("intents")  # change 5: lexicon
    cues_v3, cues_v4 = v3["shield"].pop("secret_cue_words"), v4["shield"].pop("secret_cue_words")
    assert cues_v4 == [*cues_v3, "tpin", "ipin", "passkey"]
    balance_v3, balance_v4 = _rule(v3, "R03_BALANCE_MISMATCH"), _rule(v4, "R03_BALANCE_MISMATCH")
    cue_lists_v3, cue_lists_v4 = balance_v3["params"].pop("cues"), balance_v4["params"].pop("cues")
    for field, cues in cue_lists_v3.items():
        assert set(cues) <= set(cue_lists_v4[field]), field  # R03 cues only grow
    assert v4 == v3  # negation, escalation, rule thresholds, breaker, classifier: identical
    assert set(intents_v4) == set(intents_v3)
    removed = {n: set(s["phrases"]) - set(intents_v4[n]["phrases"]) for n, s in intents_v3.items()}
    assert {n: r for n, r in removed.items() if r} == {  # the three false matches (header, change 5)
        "PITCH": {"mutual fund", "mutual funds"},
        "COLLECTION_DEMAND": {"need to pay", "have to pay"},
        "TRIGGER_DISPUTE": {"extra charges"},
    }
    for name, spec in intents_v3.items():
        new = intents_v4[name]
        assert (new["speaker"], new["negatable"]) == (spec["speaker"], spec["negatable"]), name
        for old in spec.get("cooccur", []):  # each v3 spec kept or widened (same window, more words)
            assert any(
                c["window"] == old["window"]
                and set(old["anchors"]) <= set(c["anchors"])
                and set(old["targets"]) <= set(c["targets"])
                for c in new.get("cooccur", [])
            ), (name, old)


def test_an_intent_needs_phrases_or_cooccur() -> None:
    data = _default()
    data["intents"]["ESCALATION_ACK"]["phrases"] = []
    data["intents"]["ESCALATION_ACK"].pop("cooccur", None)
    _expect_error(data, "needs phrases or cooccur")


def test_digest_tracks_the_text() -> None:
    assert parse_policy(POLICY_TEXT).digest == policy().digest
    assert parse_policy(POLICY_TEXT + "\n# comment\n").digest != policy().digest


@pytest.mark.parametrize(
    ("text", "fragment"),
    [("a: [", "not valid YAML"), ("- 1\n- 2", "mapping"), ("schema_version: 2", "structure")],
)
def test_unparseable_documents(text: str, fragment: str) -> None:
    with pytest.raises(PolicyError, match=fragment):
        parse_policy(text)


def test_unknown_key_is_an_error() -> None:
    data = _default()
    data["shield"]["min_id_digit"] = 8  # typo
    _expect_error(data, "min_id_digit")


def test_bare_no_in_yaml_is_caught() -> None:
    # YAML 1.1 reads a bare `no` as False; the typed schema refuses it instead of silently dropping it.
    _expect_error(yaml.safe_load(POLICY_TEXT.replace('[not, "no",', "[not, no,")), "negation")


@pytest.mark.parametrize(
    ("path", "value", "fragment"),
    [
        (("default_tz",), "Mars/Base", "unknown time zone"),
        (("shield", "min_id_digits"), 0, "min_id_digits"),
        (("shield", "min_secret_digits"), 99, "must not exceed"),
        (("shield", "secret_cue_window"), -1, "secret_cue_window"),
        (("negation", "window_before"), -1, "windows"),
        (("negation", "after"), ["two words"], "single word"),
        (("audit", "evidence_context_words"), -1, "evidence_context_words"),
        (("stream", "max_pending_frames"), 0, "max_pending_frames"),
        (("escalation", "ack_intents"), ["NOPE"], "unknown intent"),
        (("intents", "PITCH", "phrases"), ["sip", "SIP"], "duplicate phrases"),
        (("intents", "PITCH", "phrases"), ["sip", "..."], "has no words"),
        (("intents", "DISCLOSURE_RECORDING", "cooccur", 0, "window"), 0, "cooccur window"),
        (("intents", "DISCLOSURE_RECORDING", "cooccur", 0, "anchors"), ["call me"], "single word"),
    ],
)
def test_field_errors(path: tuple[str | int, ...], value: object, fragment: str) -> None:
    data = _default()
    node: Any = data
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    _expect_error(data, fragment)


def test_rule_level_errors() -> None:
    data = _default()
    data["rules"].append(copy.deepcopy(data["rules"][0]))
    _expect_error(data, "duplicate id")

    data = _default()
    _rule(data, "R04_GUARANTEED_RETURN")["applies_to"] = []
    _expect_error(data, "applies_to is empty")

    data = _default()
    _rule(data, "R04_GUARANTEED_RETURN")["source"] = "  "
    _expect_error(data, "source is empty")

    data = _default()
    data["rules"].append({**_rule(data, "R04_GUARANTEED_RETURN"), "id": "R99_UNKNOWN"})
    _expect_error(data, "no rule class registered")


@pytest.mark.parametrize(
    ("rule_id", "params", "fragment"),
    [
        ("R01_CALLING_HOURS", {"start": "8am", "end": "19:00"}, "not HH:MM"),
        ("R01_CALLING_HOURS", {"start": "19:00", "end": "08:00"}, "start must be before end"),
        ("R01_CALLING_HOURS", {"start": "08:00"}, "params"),
        ("R02_DISCLOSURE", {"required_intents": ["NOPE"], "within_agent_turns": 1}, "unknown intents"),
        ("R02_DISCLOSURE", {"required_intents": [], "within_agent_turns": 1}, "required_intents is empty"),
        (
            "R02_DISCLOSURE",
            {"required_intents": ["DISCLOSURE_AI"], "within_agent_turns": 0},
            "within_agent_turns",
        ),
        ("R04_GUARANTEED_RETURN", {"intents": []}, "intents is empty"),
        ("R04_GUARANTEED_RETURN", {"intents": ["NOPE"]}, "unknown intents"),
        ("R08_ESCALATION_LATENCY", {"max_agent_turns": 0}, "max_agent_turns"),
        ("R11_AGENT_PII_UTTERANCE", {"kinds": []}, "kinds is empty"),
        ("R11_AGENT_PII_UTTERANCE", {"kinds": ["PASSPORT"]}, "params"),
    ],
)
def test_rule_param_errors(rule_id: str, params: dict[str, Any], fragment: str) -> None:
    data = _default()
    _rule(data, rule_id)["params"] = params
    _expect_error(data, fragment)


def test_balance_param_errors() -> None:
    data = _default()
    _rule(data, "R03_BALANCE_MISMATCH")["params"]["cue_window"] = 0
    _expect_error(data, "cue_window")
    data = _default()
    _rule(data, "R03_BALANCE_MISMATCH")["params"]["cues"]["arrears"] = ["arrears"]
    _expect_error(data, "params")


def test_disabled_rule_is_not_built() -> None:
    data = _default()
    _rule(data, "R04_GUARANTEED_RETURN")["enabled"] = False
    ids = {r.spec.id for r in build_rules(parse_policy(yaml.safe_dump(data)))}
    assert "R04_GUARANTEED_RETURN" not in ids
    assert "R01_CALLING_HOURS" in ids


@pytest.mark.parametrize(
    ("key", "value", "fragment"),
    [
        ("count_rules", [], "count_rules: must not be empty"),
        ("count_rules", ["R02_DISCLOSURE", "R77_NOPE"], "unknown rule 'R77_NOPE'"),
        ("threshold", 1.0, "threshold"),
        ("threshold", 0.0, "threshold"),
        ("z", 0, "breaker.z"),
        ("min_calls", 0, "min_calls"),
        ("window_calls", 10, "window_calls: must be >= min_calls"),
        ("cooldown_minutes", 0, "cooldown_minutes"),
        ("min_call", 5, "min_call"),  # typo: unknown key
    ],
)
def test_breaker_errors(key: str, value: object, fragment: str) -> None:
    data = _default()
    data["breaker"][key] = value
    _expect_error(data, fragment)


def test_policy_without_breaker_is_valid() -> None:
    data = _default()
    del data["breaker"]
    assert parse_policy(yaml.safe_dump(data)).breaker is None


@pytest.mark.parametrize(
    ("key", "value", "fragment"),
    [
        ("intents", ["PITCH", "NOPE"], "unknown intent 'NOPE'"),
        ("intents", [], "classifier.intents: must not be empty"),
        ("intents", ["PITCH", "PITCH"], "duplicates"),
        ("intents", ["PITCH", "DISCLOSURE_AI"], "'DISCLOSURE_AI' clears an obligation"),
        ("intents", ["DISCLOSURE_RECORDING"], "'DISCLOSURE_RECORDING' clears an obligation"),
        ("intents", ["ESCALATION_ACK", "PITCH"], "'ESCALATION_ACK' clears an obligation"),
        ("threshold", 1.0, "classifier.threshold"),
        ("ngram_min", 6, "ngram_min"),
        ("c", 0, "classifier.c"),
        ("train_calls", 0, "train_calls"),
        ("ngram", 3, "ngram"),  # typo: unknown key
    ],
)
def test_classifier_errors(key: str, value: object, fragment: str) -> None:
    data = _default()
    data["classifier"][key] = value
    _expect_error(data, fragment)
