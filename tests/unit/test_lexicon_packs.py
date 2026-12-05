"""The lexicon on every line of the dev and held-out packs (policy change 5, v4).

Each simulated turn must carry exactly the intents its template categories express
(``sim.intent_labels``): no false match, no miss. v3 was checked only on dev and on hand-written
cases, and read the held-out question "will there be extra charges" as a dispute (AI_LOG #30); the
last test shows this check reports exactly that.

Held-out has been a development set since v3 (its misses informed v3), so pinning it here costs no
test data. The out-of-sample packs, blind and blind2, are never read by a test of the lexicon.
One exception, by design: a hold line ("one moment while i transfer you") may read as an
escalation acknowledgement. It is said after a transfer, so the acknowledgement changes nothing.
"""

from __future__ import annotations

from functools import cache

import pytest

from tests.factories import policy
from yuguard.adapters.policy_files import default_policy_path, load_policy
from yuguard.adapters.train import turn_examples
from yuguard.core.intents import IntentTagger
from yuguard.core.pii_shield import shield_text
from yuguard.core.policy import Policy
from yuguard.core.redaction import RawText
from yuguard.sim.generator import Oracle, make_call
from yuguard.sim.intent_labels import LABELLED_INTENTS
from yuguard.sim.pack import Pack, load_pack

PACKS = ("dev", "heldout")
SEED = 11
CALLS = 3000
ALLOWED_EXTRA = {"hold": frozenset({"ESCALATION_ACK"})}
OPENINGS = ("both", "recording_only", "ai_only", "none", "negated")


def _pack_line_ids(pack: Pack) -> set[str]:
    """Every line of the pack, as the id the simulator gives it (balance lines without ok/wrong)."""
    a, c = pack.agent, pack.customer
    lists: dict[str, tuple[str, ...]] = {
        **{f"opening_{k}": getattr(a.opening, k) for k in OPENINGS},
        **{k: getattr(a, k) for k in ("neutral", "closing", "guarantee", "guarantee_negated", "pitch")},
        **{k: getattr(a, k) for k in ("demand", "ack", "hold")},
        **{f"balance.{k}": getattr(a.balance, k) for k in ("outstanding", "emi", "min_due")},
        **{f"agent_pii.{k}": v for k, v in a.pii_readout.items()},
        "greeting": c.greeting,
        "customer_neutral": c.neutral,
        **{f"trigger_{k}": getattr(c.triggers, k) for k in ("opt_out", "human", "distress", "dispute")},
        "trigger_negated": c.trigger_negated,
        **{f"customer_pii.{k}": v for k, v in c.pii_share.items()},
    }
    return {f"{name}.{i}" for name, lines in lists.items() for i in range(len(lines))}


def _line_id(category: str) -> str:
    for item in ("balance_ok.", "balance_wrong."):
        if category.startswith(item):
            return "balance." + category.removeprefix(item)
    return category


@cache
def _seen_line_ids(pack_name: str) -> frozenset[str]:
    pack, oracle = load_pack(pack_name), Oracle(policy())
    seen: set[str] = set()
    for index in range(CALLS):
        for note in make_call(pack, oracle, SEED, index).label.notes:
            seen.update(_line_id(c) for c in note.categories.split("+"))
    return frozenset(seen)


def _misread_turns(pack_name: str, pol: Policy, calls: int) -> list[tuple[str, str, list[str]]]:
    """(lines, shielded text, intents found) of each distinct turn the lexicon reads wrongly."""
    tagger = IntentTagger(pol)  # lexicon only
    wrong: list[tuple[str, str, list[str]]] = []
    for ex in turn_examples(pack_name, pol, SEED, calls):
        turn = tagger.tag(shield_text(RawText(str(ex.text)), pol.shield), ex.speaker, 1)
        got = turn.intent_names & LABELLED_INTENTS
        extra = (ALLOWED_EXTRA.get(line.split(".", 1)[0], frozenset()) for line in ex.lines)
        allowed = ex.intents.union(*extra)
        if not ex.intents <= got <= allowed:
            wrong.append(("+".join(ex.lines), str(ex.text), sorted(got)))
    return wrong


@pytest.mark.parametrize("pack_name", PACKS)
def test_the_simulated_calls_use_every_line(pack_name: str) -> None:
    assert _seen_line_ids(pack_name) == _pack_line_ids(load_pack(pack_name))


@pytest.mark.parametrize("pack_name", PACKS)
def test_the_lexicon_reads_every_turn_as_its_categories(pack_name: str) -> None:
    assert _misread_turns(pack_name, policy(), CALLS) == []


def test_the_check_reports_v3s_false_dispute() -> None:
    """Not vacuous: on v3 the same check reports the held-out question read as a dispute."""
    v3 = load_policy(default_policy_path().parent / "v3.yaml")
    wrong = _misread_turns("heldout", v3, 300)
    assert any(lines == "customer_neutral.7" and "TRIGGER_DISPUTE" in got for lines, _, got in wrong)
