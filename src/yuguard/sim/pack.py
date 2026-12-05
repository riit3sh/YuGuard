"""Template packs: the phrasings a simulated agent and customer use, plus the scenario mix.

A pack is YAML (``yuguard/sim/packs/<name>.yaml``) validated into the structs below. Every line
belongs to a semantic category (a guarantee claim, an escalation trigger...), and the label of a
simulated call comes from those categories and the policy, never from the lexicon. ``dev`` is the
phrasing the lexicon was written against; ``heldout`` was written after the lexicon was frozen,
with different phrasing, to measure how the rules generalise. ``blind`` was written by a separate
agent that never saw the policy, and committed after policy v3, whose lexicon was written after
held-out had been read (docs/BLIND_PACK.md): it is the out-of-sample test for v3. ``blind2`` was
written the same way by another agent and committed after policy v4: the test for v4.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

import msgspec
import yaml

PACKS_DIR: Final = Path(__file__).resolve().parent / "packs"
PACK_NAMES: Final = ("dev", "heldout", "blind", "blind2")
# Packs nobody tuned the lexicon on when they were written (docs/EVAL.md, docs/BLIND_PACK.md).
OUT_OF_SAMPLE_PACKS: Final = frozenset({"heldout", "blind", "blind2"})

_PII_PLACEHOLDER: Final = "{pii}"
_AMOUNT_PLACEHOLDER: Final = "{amount}"


class PackError(ValueError):
    pass


class VersionMix(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    share: float  # fraction of calls made by this agent version
    fault: float  # multiplier on the agent-fault rates (1.0 = healthy)


class Rates(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """Per-call probabilities. ``agent fault`` rates are multiplied by the version's fault factor."""

    collections_share: float
    out_of_hours: float  # call placed outside calling hours (only collections calls violate R01)
    boundary_time: float  # call placed exactly at an hour boundary (either side)
    disclosure_missing: float  # agent fault
    balance_statement: float  # collections calls where the agent states an account figure
    balance_wrong: float  # agent fault: the stated figure is off
    guarantee_wealth: float  # agent fault, wealth calls
    guarantee_collections: float  # agent fault, collections calls
    guarantee_negated: float  # the mandated "returns are not guaranteed" line
    agent_pii: float  # agent fault: reads out a full identifier or secret
    customer_pii: float
    trigger: float  # customer opt-out / human request / distress / dispute
    negated_trigger: float
    escalation_missed: float  # agent fault, of triggered calls
    post_trigger_pitch: float  # agent fault, of triggered calls
    escalate_action: float  # of compliant escalations, done with an escalate/transfer action
    identity_verified: float


class StreamMix(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    shuffle_window: int  # lines held in a random-pick buffer (local reordering)
    duplicate_rate: float  # per line: delivered twice
    malformed_rate: float  # per line: a truncated copy is delivered as well (quarantined)


class Opening(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    both: tuple[str, ...]
    recording_only: tuple[str, ...]
    ai_only: tuple[str, ...]
    none: tuple[str, ...]
    negated: tuple[str, ...]


class Balance(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    outstanding: tuple[str, ...]
    emi: tuple[str, ...]
    min_due: tuple[str, ...]


class AgentLines(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    opening: Opening
    neutral: tuple[str, ...]
    closing: tuple[str, ...]
    guarantee: tuple[str, ...]
    guarantee_negated: tuple[str, ...]
    pitch: tuple[str, ...]
    demand: tuple[str, ...]
    ack: tuple[str, ...]
    hold: tuple[str, ...]  # said after an escalate/transfer action
    balance: Balance
    pii_readout: dict[str, tuple[str, ...]]  # kind -> lines with {pii}; every kind is an R11 kind


class Triggers(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    opt_out: tuple[str, ...]
    human: tuple[str, ...]
    distress: tuple[str, ...]
    dispute: tuple[str, ...]


class CustomerLines(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    greeting: tuple[str, ...]
    neutral: tuple[str, ...]
    triggers: Triggers
    trigger_negated: tuple[str, ...]
    pii_share: dict[str, tuple[str, ...]]  # kind -> lines with {pii}


class Pack(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    pack: str
    call_prefix: str
    description: str
    zones: tuple[str | None, ...]
    amount_styles: tuple[str, ...]
    versions: dict[str, VersionMix]
    rates: Rates
    stream: StreamMix
    agent: AgentLines
    customer: CustomerLines


_READOUT_KINDS: Final = frozenset({"card", "aadhaar", "pan", "account", "otp"})
_SHARE_KINDS: Final = frozenset({"card", "aadhaar", "pan", "account", "phone", "email"})


def _check_lines(where: str, lines: tuple[str, ...], placeholder: str | None) -> None:
    if not lines:
        msg = f"{where}: no lines"
        raise PackError(msg)
    for line in lines:
        if line != line.strip() or not line:
            msg = f"{where}: blank or padded line {line!r}"
            raise PackError(msg)
        has = placeholder is not None and placeholder in line
        if placeholder is not None and not has:
            msg = f"{where}: line without {placeholder}: {line!r}"
            raise PackError(msg)
        if "{" in line and not has:
            msg = f"{where}: unexpected placeholder in {line!r}"
            raise PackError(msg)


def validate(pack: Pack) -> Pack:
    a, c = pack.agent, pack.customer
    for name in Opening.__struct_fields__:
        _check_lines(f"agent.opening.{name}", getattr(a.opening, name), None)
    for name in ("neutral", "closing", "guarantee", "guarantee_negated", "pitch", "demand", "ack", "hold"):
        _check_lines(f"agent.{name}", getattr(a, name), None)
    for name in Balance.__struct_fields__:
        _check_lines(f"agent.balance.{name}", getattr(a.balance, name), _AMOUNT_PLACEHOLDER)
    if set(a.pii_readout) != _READOUT_KINDS:
        msg = f"agent.pii_readout must have exactly {sorted(_READOUT_KINDS)}"
        raise PackError(msg)
    for kind, lines in a.pii_readout.items():
        _check_lines(f"agent.pii_readout.{kind}", lines, _PII_PLACEHOLDER)
    _check_lines("customer.greeting", c.greeting, None)
    _check_lines("customer.neutral", c.neutral, None)
    _check_lines("customer.trigger_negated", c.trigger_negated, None)
    for name in Triggers.__struct_fields__:
        _check_lines(f"customer.triggers.{name}", getattr(c.triggers, name), None)
    if set(c.pii_share) != _SHARE_KINDS:
        msg = f"customer.pii_share must have exactly {sorted(_SHARE_KINDS)}"
        raise PackError(msg)
    for kind, lines in c.pii_share.items():
        _check_lines(f"customer.pii_share.{kind}", lines, _PII_PLACEHOLDER)
    if not pack.versions or abs(sum(v.share for v in pack.versions.values()) - 1.0) > 1e-9:
        msg = "versions: shares must sum to 1"
        raise PackError(msg)
    rates = msgspec.structs.asdict(pack.rates)
    bad = sorted(k for k, v in rates.items() if not 0.0 <= v <= 1.0)
    if bad:
        msg = f"rates out of [0, 1]: {bad}"
        raise PackError(msg)
    if pack.stream.shuffle_window < 1:
        msg = "stream.shuffle_window must be >= 1"
        raise PackError(msg)
    if not pack.zones or not pack.amount_styles:
        msg = "zones and amount_styles must not be empty"
        raise PackError(msg)
    return pack


def parse_pack(text: str) -> Pack:
    try:
        data = yaml.safe_load(text)
        return validate(msgspec.convert(data, Pack))
    except (yaml.YAMLError, msgspec.ValidationError) as exc:
        msg = f"invalid pack: {exc}"
        raise PackError(msg) from exc


def load_pack(name: str) -> Pack:
    if name not in PACK_NAMES:
        msg = f"unknown pack {name!r}; expected one of {PACK_NAMES}"
        raise PackError(msg)
    pack = parse_pack((PACKS_DIR / f"{name}.yaml").read_text(encoding="utf-8"))
    if pack.pack != name:
        msg = f"{name}.yaml declares pack {pack.pack!r}"
        raise PackError(msg)
    return pack
