"""R01: collections calls only inside the allowed local window, half-open [start, end).

Checked once, on call_start, against the call's event time (frame ts) in the customer's time
zone. Scope: call initiation time only; a call that starts in the window and runs past the end
is not flagged.
"""

from __future__ import annotations

import re
from datetime import time
from typing import ClassVar, Final

import msgspec

from yuguard.core.policy import Policy, PolicyError
from yuguard.core.rules.base import CallContext, Finding, Rule
from yuguard.core.rules.registry import register
from yuguard.core.types import Detector

_HHMM: Final = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")


class CallingHoursParams(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    start: str
    end: str


def parse_hhmm(value: str) -> time:
    m = _HHMM.fullmatch(value)
    if m is None:
        msg = f"time {value!r} is not HH:MM"
        raise PolicyError(msg)
    return time(int(m.group(1)), int(m.group(2)))


@register
class CallingHours(Rule[CallingHoursParams]):
    rule_id: ClassVar[str] = "R01_CALLING_HOURS"
    params_type: ClassVar[type[msgspec.Struct]] = CallingHoursParams

    def setup(self, policy: Policy) -> None:  # noqa: ARG002 - no cross-references
        self.start = parse_hhmm(self.params.start)
        self.end = parse_hhmm(self.params.end)
        if not self.start < self.end:
            msg = "start must be before end (windows across midnight are not supported)"
            raise PolicyError(msg)

    def on_call_start(self, ctx: CallContext) -> Finding | None:
        local = ctx.start_ts.astimezone(ctx.tz)
        if self.start <= local.time().replace(tzinfo=None) < self.end:
            return None
        return Finding(
            span=None,
            detector=Detector.STRUCTURAL,
            confidence=1.0,
            detail=f"call started {local:%Y-%m-%d %H:%M:%S} {ctx.tz_name}, outside "
            f"[{self.params.start}, {self.params.end})",
        )
