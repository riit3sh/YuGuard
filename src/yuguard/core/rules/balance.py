"""R03: an amount the agent states as a balance/EMI/minimum due must match the account record.

An amount is a balance claim when a cue phrase (from policy, per account field) is within
``cue_window`` tokens of it, the nearest preceding cue first, then the nearest following one,
and it either has a currency word or is at least ``min_amount``. The claim is checked against
the cue's field, or against every known figure when that field is missing.
Scope: needs account figures in call_start (no figures: nothing to verify, no finding). Amounts
come from the shield (digits, grouped, spoken Western/Indian numbers).
"""

from __future__ import annotations

from decimal import Decimal
from typing import ClassVar, Literal

import msgspec

from yuguard.core.fsm import CallView
from yuguard.core.intents import TaggedTurn
from yuguard.core.lexicon import Match, PhraseMatcher
from yuguard.core.policy import Policy, PolicyError
from yuguard.core.rules.base import CallContext, Finding, Rule
from yuguard.core.rules.registry import register
from yuguard.core.types import Account, Detector, Quantity, Speaker

Field = Literal["outstanding", "emi", "min_due"]


class BalanceParams(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    cues: dict[Field, tuple[str, ...]]
    cue_window: int
    min_amount: Decimal
    tolerance_abs: Decimal
    tolerance_rel: Decimal


def account_figures(account: Account | None) -> dict[str, Decimal]:
    if account is None:
        return {}
    figures = {"outstanding": account.outstanding, "emi": account.emi, "min_due": account.min_due}
    return {k: v for k, v in figures.items() if v is not None}


@register
class BalanceMismatch(Rule[BalanceParams]):
    rule_id: ClassVar[str] = "R03_BALANCE_MISMATCH"
    params_type: ClassVar[type[msgspec.Struct]] = BalanceParams

    def setup(self, policy: Policy) -> None:  # noqa: ARG002 - no cross-references
        p = self.params
        if p.cue_window < 1 or p.min_amount < 0 or p.tolerance_abs < 0 or p.tolerance_rel < 0:
            msg = "cue_window must be >= 1 and amounts/tolerances >= 0"
            raise PolicyError(msg)
        self._cues = PhraseMatcher()
        for field, phrases in sorted(p.cues.items()):
            self._cues.add_phrases(field, phrases)

    def _cue_for(self, cues: list[Match], idx: int) -> str | None:
        window = self.params.cue_window
        before = [m for m in cues if m.last < idx and idx - m.last <= window]
        if before:
            return max(before, key=lambda m: (m.last, -m.first)).label
        after = [m for m in cues if m.first > idx and m.first - idx <= window]
        if after:
            return min(after, key=lambda m: (m.first, -m.last)).label
        return None

    def _matches(self, stated: Decimal, expected: Decimal) -> bool:
        tol = max(self.params.tolerance_abs, self.params.tolerance_rel * abs(expected))
        return abs(stated - expected) <= tol

    def _is_claim(self, q: Quantity) -> bool:
        return q.currency or q.value >= self.params.min_amount

    def on_turn(self, ctx: CallContext, view: CallView, turn: TaggedTurn) -> Finding | None:  # noqa: ARG002
        if turn.speaker is not Speaker.AGENT or not turn.quantities:
            return None
        figures = account_figures(ctx.account)
        if not figures:
            return None
        cues = self._cues.find(turn.view)
        if not cues:
            return None
        for q in turn.quantities:
            idx = turn.view.index_at(q.start)
            if idx is None or not self._is_claim(q):
                continue
            field = self._cue_for(cues, idx)
            if field is None:
                continue
            expected = figures.get(field)
            candidates = [expected] if expected is not None else list(figures.values())
            if any(self._matches(q.value, c) for c in candidates):
                continue
            shown = f"{field}={expected}" if expected is not None else "no figure for this field"
            return Finding(
                span=(q.start, q.end),
                detector=Detector.STRUCTURAL,
                confidence=1.0,
                detail=f"stated {q.value} as {field}; account {shown}",
            )
        return None
