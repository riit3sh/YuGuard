"""Rule registry: ``@register`` binds a rule id to its class; ``build_rules`` instantiates the policy's rules.

Adding a rule = one new module with one ``@register``-ed class + one YAML entry. Nothing else changes.
"""

from __future__ import annotations

from typing import Any

import msgspec

from yuguard.core.policy import Policy, PolicyError
from yuguard.core.rules.base import AnyRule, Rule

_REGISTRY: dict[str, type[AnyRule]] = {}


def register[R: type[Rule[Any]]](cls: R) -> R:
    rule_id = cls.rule_id
    if rule_id in _REGISTRY and _REGISTRY[rule_id] is not cls:
        msg = f"rule id {rule_id!r} registered twice"
        raise ValueError(msg)
    _REGISTRY[rule_id] = cls
    return cls


def registered_ids() -> frozenset[str]:
    return frozenset(_REGISTRY)


def build_rules(policy: Policy) -> tuple[AnyRule, ...]:
    """Instantiate enabled rules in policy order. Unknown ids and bad params are PolicyErrors."""
    rules: list[AnyRule] = []
    problems: list[str] = []
    for spec in policy.rules:
        if not spec.enabled:
            continue
        cls = _REGISTRY.get(spec.id)
        if cls is None:
            problems.append(f"rules.{spec.id}: no rule class registered with this id")
            continue
        try:
            params = msgspec.convert(spec.params, cls.params_type)
        except msgspec.ValidationError as exc:
            problems.append(f"rules.{spec.id}.params: {exc}")
            continue
        try:
            rules.append(cls(spec, params, policy))
        except PolicyError as exc:
            problems.append(f"rules.{spec.id}: {exc}")
    if problems:
        raise PolicyError("; ".join(problems))
    return tuple(rules)
