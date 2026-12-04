"""Pluggable rules. Importing this package registers every built-in rule (see registry.py)."""

from yuguard.core.rules import agent_pii, balance, calling_hours, disclosure, escalation, intent_rules
from yuguard.core.rules.registry import build_rules, register, registered_ids

__all__ = [
    "agent_pii",
    "balance",
    "build_rules",
    "calling_hours",
    "disclosure",
    "escalation",
    "intent_rules",
    "register",
    "registered_ids",
]
