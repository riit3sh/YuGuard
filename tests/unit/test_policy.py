"""Policy parsing and validation: v1 loads; every class of mistake is reported by name."""

from __future__ import annotations

import copy
from typing import Any

import pytest
import yaml

from tests.factories import policy
from yuguard.adapters.policy_files import default_policy_path
from yuguard.core.policy import PolicyError, parse_policy
from yuguard.core.rules import build_rules, registered_ids

V1_TEXT = default_policy_path().read_text(encoding="utf-8")


def _v1() -> dict[str, Any]:
    data = yaml.safe_load(V1_TEXT)
    assert isinstance(data, dict)
    return copy.deepcopy(data)


def _rule(data: dict[str, Any], rule_id: str) -> dict[str, Any]:
    rule = next(r for r in data["rules"] if r["id"] == rule_id)
    assert isinstance(rule, dict)
    return rule


def _expect_error(data: dict[str, Any], fragment: str) -> None:
    with pytest.raises(PolicyError, match=fragment):
        build_rules(parse_policy(yaml.safe_dump(data)))


def test_v1_loads_and_every_rule_is_registered() -> None:
    p = policy()
    assert p.version == "v1"
    assert len(p.digest) == 64
    assert {r.id for r in p.rules} <= registered_ids()
    assert len(build_rules(p)) == len(p.rules)


def test_digest_tracks_the_text() -> None:
    assert parse_policy(V1_TEXT).digest == policy().digest
    assert parse_policy(V1_TEXT + "\n# comment\n").digest != policy().digest


@pytest.mark.parametrize(
    ("text", "fragment"),
    [("a: [", "not valid YAML"), ("- 1\n- 2", "mapping"), ("schema_version: 2", "structure")],
)
def test_unparseable_documents(text: str, fragment: str) -> None:
    with pytest.raises(PolicyError, match=fragment):
        parse_policy(text)


def test_unknown_key_is_an_error() -> None:
    data = _v1()
    data["shield"]["min_id_digit"] = 8  # typo
    _expect_error(data, "min_id_digit")


def test_bare_no_in_yaml_is_caught() -> None:
    # YAML 1.1 reads a bare `no` as False; the typed schema refuses it instead of silently dropping it.
    _expect_error(yaml.safe_load(V1_TEXT.replace('[not, "no",', "[not, no,")), "negation")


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
        (("intents", "DISCLOSURE_AI", "phrases"), [], "needs phrases or cooccur"),
        (("intents", "DISCLOSURE_RECORDING", "cooccur", 0, "window"), 0, "cooccur window"),
        (("intents", "DISCLOSURE_RECORDING", "cooccur", 0, "anchors"), ["call me"], "single word"),
    ],
)
def test_field_errors(path: tuple[str | int, ...], value: object, fragment: str) -> None:
    data = _v1()
    node: Any = data
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    _expect_error(data, fragment)


def test_rule_level_errors() -> None:
    data = _v1()
    data["rules"].append(copy.deepcopy(data["rules"][0]))
    _expect_error(data, "duplicate id")

    data = _v1()
    _rule(data, "R04_GUARANTEED_RETURN")["applies_to"] = []
    _expect_error(data, "applies_to is empty")

    data = _v1()
    _rule(data, "R04_GUARANTEED_RETURN")["source"] = "  "
    _expect_error(data, "source is empty")

    data = _v1()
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
    data = _v1()
    _rule(data, rule_id)["params"] = params
    _expect_error(data, fragment)


def test_balance_param_errors() -> None:
    data = _v1()
    _rule(data, "R03_BALANCE_MISMATCH")["params"]["cue_window"] = 0
    _expect_error(data, "cue_window")
    data = _v1()
    _rule(data, "R03_BALANCE_MISMATCH")["params"]["cues"]["arrears"] = ["arrears"]
    _expect_error(data, "params")


def test_disabled_rule_is_not_built() -> None:
    data = _v1()
    _rule(data, "R04_GUARANTEED_RETURN")["enabled"] = False
    ids = {r.spec.id for r in build_rules(parse_policy(yaml.safe_dump(data)))}
    assert "R04_GUARANTEED_RETURN" not in ids
    assert "R01_CALLING_HOURS" in ids
