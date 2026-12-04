"""Sealed text types that make "redact before persistence" a type-level rule.

``RawText`` wraps text that may contain PII. It hides its content from ``repr``, ``str`` and
f-strings, so an accidental log line or exception message cannot leak it. Only the PII shield
reads the value, through :meth:`RawText.expose_for_shield` (checked by an architecture test).

``RedactedText`` is a ``str`` subclass that only the shield can mint (via ``_mint``, checked by
an architecture test). mypy --strict rejects a plain ``str`` wherever ``RedactedText`` is
required, so raw text cannot flow into rules, audit records or reports. A slice of redacted
text is still redacted, so evidence spans stay ``RedactedText``.
"""

from __future__ import annotations

from typing import Final, final

_MINT_TOKEN: Final = object()


@final
class RawText:
    """Text that may contain PII. Its content never appears in repr/str/format."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def expose_for_shield(self) -> str:
        """Return the raw value. Only ``yuguard.core.pii_shield`` may call this."""
        return self._value

    def __len__(self) -> int:
        return len(self._value)

    def __repr__(self) -> str:
        return f"RawText(<{len(self._value)} chars hidden>)"

    __str__ = __repr__

    def __format__(self, format_spec: str) -> str:
        return repr(self)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, RawText) and other._value == self._value

    def __hash__(self) -> int:
        # Hash of a constant: RawText is never meant to be a dict key or set member.
        return 0


@final
class RedactedText(str):
    """Text that has passed through the PII shield."""

    __slots__ = ()

    def __new__(cls, value: str, token: object = None) -> RedactedText:
        if token is not _MINT_TOKEN:
            msg = "RedactedText can only be created by the PII shield"
            raise TypeError(msg)
        return super().__new__(cls, value)

    def slice(self, start: int, end: int) -> RedactedText:
        """A substring of redacted text is still redacted."""
        return RedactedText(str.__getitem__(self, slice(start, end)), _MINT_TOKEN)

    @staticmethod
    def join_redacted(parts: list[RedactedText], sep: str = " ") -> RedactedText:
        """Join redacted parts. ``sep`` must not contain digits or letters."""
        if any(ch.isalnum() for ch in sep):
            msg = "separator must not contain letters or digits"
            raise ValueError(msg)
        return RedactedText(sep.join(parts), _MINT_TOKEN)


EMPTY_REDACTED: Final = RedactedText("", _MINT_TOKEN)


def _mint(value: str) -> RedactedText:
    """Create ``RedactedText``. Only ``yuguard.core.pii_shield`` may call this."""
    return RedactedText(value, _MINT_TOKEN)
