"""Streaming PII shield: raw transcript chunks in, ``RedactedText`` out.

How it works (and why any chunking gives the same output):

1. Chunks are concatenated into a buffer and split into **words** at whitespace. The trailing
   word is held back until whitespace (or ``close()``) proves it complete. Words longer than
   ``max_word_chars`` are cut at fixed offsets inside the word. So the word sequence depends
   only on the concatenated text, never on chunk boundaries.
2. Words go through a left-to-right fold. Words that can be part of a number or ID (digits,
   number words, separators, single letters, mixed alphanumerics, short all-caps words) are
   held in a **run** until a non-run word or ``close()`` ends it; then the whole run is
   interpreted at once. Context cues (OTP, PIN, CVV ...) only look **backwards**. The fold's
   output is therefore a function of the word sequence alone.
3. A closed run is parsed into number groups (see ``normalizer``) and then into **chains**
   (groups separated only by spaces/-/,/.). Redaction is fail-closed:
   - a chain of two or more groups, or one plain digit group, with >= ``min_id_digits`` digits is redacted;
   - after a secret cue, >= ``min_secret_digits`` digits are redacted;
   - a single value-speech group ("one lakh fifty thousand", "1,50,000") is an amount unless it
     has more than ``max_quantity_digits`` digits;
   - a run whose letters+digits contain a PAN pattern is redacted whole;
   - a run longer than ``max_run_words`` is redacted whole (bounded memory).
   Checksums only pick the label ([CARD], [AADHAAR], ...); they never un-redact.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

from yuguard.core.checksums import luhn_ok, verhoeff_ok
from yuguard.core.normalizer import (
    Kind,
    NumberGroup,
    Token,
    is_numeric_subtoken,
    lex,
    normalize_word,
    parse_numbers,
    subtokens,
)
from yuguard.core.redaction import RawText, RedactedText, _mint
from yuguard.core.types import EntityKind, EntityTag, Quantity, ShieldConfig, ShieldedTurn

# "O" stands for a lone "o" token: the normalizer reads it as a spoken zero next to digits, but in
# a PAN it may be the letter O ("ABCDE1234O"), so it may fill a letter or a digit position.
_PAN_RE: Final = re.compile(r"[a-zO]{5}[0-9O]{4}[a-zO]")
_LONE_O: Final = "o"
_EMAIL_RE: Final = re.compile(r"[^@]+@[^@]+")
_CHAIN_JOINERS: Final = frozenset({Kind.SEP, Kind.COMMA, Kind.DOT})


def classify_digits(digits: str) -> tuple[EntityKind, bool | None]:
    """Label for a digit string that is already being redacted. Returns (kind, checksum_ok)."""
    n = len(digits)
    if 13 <= n <= 19:
        return (EntityKind.CARD, True) if luhn_ok(digits) else (EntityKind.ID, False)
    if n == 12 and digits[0] in "23456789" and verhoeff_ok(digits):
        return EntityKind.AADHAAR, True
    if (
        (n == 10 and digits[0] in "6789")
        or (n == 12 and digits.startswith("91") and digits[2] in "6789")
        or (n == 11 and digits[0] == "0" and digits[1] in "6789")
    ):
        return EntityKind.PHONE, None
    return EntityKind.ID, None


@dataclass(frozen=True, slots=True)
class _RunWord:
    norm: str
    secret_cue_active: bool


class _Output:
    """Accumulates output pieces (joined by single spaces) and their spans."""

    __slots__ = ("entities", "length", "pieces", "quantities")

    def __init__(self) -> None:
        self.pieces: list[str] = []
        self.entities: list[EntityTag] = []
        self.quantities: list[Quantity] = []
        self.length = 0

    def _append(self, text: str) -> tuple[int, int]:
        start = self.length + 1 if self.pieces else 0
        self.pieces.append(text)
        self.length = start + len(text)
        return start, self.length

    def text(self, text: str) -> None:
        self._append(text)

    def entity(self, kind: EntityKind, checksum_ok: bool | None = None) -> None:
        start, end = self._append(f"[{kind.value}]")
        self.entities.append(EntityTag(kind, start, end, checksum_ok))

    def quantity(self, text: str, value: Decimal, currency: bool) -> None:
        start, end = self._append(text)
        self.quantities.append(Quantity(value, currency, start, end))

    def since(self, mark: int) -> RedactedText:
        return _mint(" ".join(self.pieces[mark:]))


class TurnShield:
    """Redacts one speaker turn delivered as any number of chunks."""

    def __init__(self, config: ShieldConfig) -> None:
        self._cfg = config
        self._pending = ""  # raw trailing partial word; never leaves this object
        self._run: list[_RunWord] = []
        self._overflow = False
        self._cue_remaining = 0
        self._out = _Output()
        self._closed = False

    # ---- public API -------------------------------------------------------------------
    def feed(self, chunk: RawText) -> RedactedText:
        """Add a chunk; return the newly finalized redacted text (may be empty)."""
        if self._closed:
            msg = "feed() after close()"
            raise RuntimeError(msg)
        mark = len(self._out.pieces)
        text = self._pending + chunk.expose_for_shield()
        cut = len(text)
        while cut > 0 and not text[cut - 1].isspace():
            cut -= 1
        complete, pending = text[:cut], text[cut:]
        for word in complete.split():
            self._word(word)
        limit = self._cfg.max_word_chars
        while len(pending) >= limit:
            self._word_piece(pending[:limit])
            pending = pending[limit:]
        self._pending = pending
        return self._out.since(mark)

    def finish(self) -> tuple[RedactedText, ShieldedTurn]:
        """Flush held text. Returns (the last streamed emission, the whole redacted turn).

        Streaming consumers need the tail: text held back at the end of a turn is only
        released here.
        """
        mark = len(self._out.pieces)
        if not self._closed:
            if self._pending:
                self._word(self._pending)
                self._pending = ""
            self._close_run()
            self._closed = True
        out = self._out
        turn = ShieldedTurn(_mint(" ".join(out.pieces)), tuple(out.entities), tuple(out.quantities))
        return out.since(mark), turn

    def close(self) -> ShieldedTurn:
        """Flush held text and return the whole redacted turn."""
        return self.finish()[1]

    # ---- word fold ----------------------------------------------------------------------
    def _word(self, raw_word: str) -> None:
        limit = self._cfg.max_word_chars
        for k in range(0, len(raw_word), limit):
            self._word_piece(raw_word[k : k + limit])

    def _word_piece(self, raw_word: str) -> None:
        norm = normalize_word(raw_word)
        if not norm:
            return
        subs = subtokens(norm)
        cue_active = self._cue_remaining > 0
        if not self._cfg.secret_cue_words.isdisjoint(subs):
            self._cue_remaining = self._cfg.secret_cue_window
        elif self._cue_remaining > 0:
            self._cue_remaining -= 1

        if "@" in norm and _EMAIL_RE.fullmatch(norm):
            self._close_run()
            self._out.entity(EntityKind.EMAIL)
        elif _is_run_word(raw_word, norm, subs):
            self._add_to_run(_RunWord(norm, cue_active))
        else:
            self._close_run()
            self._out.text(norm)

    def _add_to_run(self, word: _RunWord) -> None:
        if self._overflow:
            return
        self._run.append(word)
        if len(self._run) > self._cfg.max_run_words:
            self._run.clear()
            self._overflow = True
            self._out.entity(EntityKind.OVERFLOW)

    def _close_run(self) -> None:
        if self._overflow:
            self._overflow = False
            return
        if self._run:
            _RunRenderer(self._cfg, self._run, self._out).render()
            self._run = []


def _is_run_word(raw_word: str, norm: str, subs: list[str]) -> bool:
    """Can this word be part of a number or identifier? Depends on the word alone.

    True if the word mixes letters and digits, or every subtoken is numeric (digits, number
    words, separators) or a single letter, or it is a short all-caps word (a possible PAN block
    like "ABCDE"). One pass over the subtokens: this runs once per word (profile, Phase 4).
    """
    if not subs:
        return False
    has_alpha = has_digit = False
    all_run = True
    for s in subs:
        alpha = s.isalpha()
        if alpha:
            has_alpha = True
        elif s.isdigit():
            has_digit = True
        if all_run and not (is_numeric_subtoken(s) or (alpha and len(s) == 1)):
            all_run = False
    if all_run or (has_alpha and has_digit):
        return True
    return has_alpha and 2 <= len(norm) <= 5 and norm.isalpha() and _all_caps(raw_word)


def _all_caps(raw_word: str) -> bool:
    if raw_word.isascii():
        return raw_word.isupper()  # ASCII is unchanged by NFKC and its cased characters are its letters
    letters = [c for c in unicodedata.normalize("NFKC", raw_word) if c.isalpha()]
    return bool(letters) and all(c.isupper() for c in letters)


class _RunRenderer:
    """Interprets one closed run: number groups -> chains -> redact or keep."""

    def __init__(self, cfg: ShieldConfig, run: list[_RunWord], out: _Output) -> None:
        self._cfg = cfg
        self._run = run
        self._out = out
        self._tokens = lex([w.norm for w in run])

    def render(self) -> None:
        segments = parse_numbers(self._tokens)
        if self._contains_pan(segments):
            self._out.entity(EntityKind.PAN)
            return
        chain: list[NumberGroup] = []
        currency_before = False
        prev_kind: Kind | None = None  # last non-joiner pass-through token kind
        for seg in segments:
            if isinstance(seg, NumberGroup):
                if not chain:
                    currency_before = prev_kind is Kind.CURRENCY
                chain.append(seg)
                prev_kind = None
                continue
            if seg.kind in _CHAIN_JOINERS:
                continue  # separators join groups ("4111-1111", "rs. 500") and render as nothing
            if chain:
                self._finish_chain(chain, currency_before or seg.kind is Kind.CURRENCY)
                chain = []
            self._passthrough(seg)
            prev_kind = seg.kind
        if chain:
            self._finish_chain(chain, currency_before)

    def _contains_pan(self, segments: list[NumberGroup | Token]) -> bool:
        parts: list[str] = []
        for seg in segments:
            if isinstance(seg, NumberGroup):
                lone_o = seg.end - seg.start == 1 and self._tokens[seg.start].text == _LONE_O
                parts.append("O" if lone_o else seg.digits)
            elif seg.text.isalpha():
                parts.append(seg.text)
        return _PAN_RE.search("".join(parts)) is not None

    def _passthrough(self, tok: Token) -> None:
        if tok.text.isalnum() or tok.kind is Kind.CURRENCY:
            self._out.text(tok.text)

    def _secret(self, chain: list[NumberGroup]) -> bool:
        return any(self._run[self._tokens[g.start].word].secret_cue_active for g in chain)

    def _finish_chain(self, chain: list[NumberGroup], currency: bool) -> None:
        cfg = self._cfg
        digits = "".join(ch for g in chain for ch in g.digits if ch.isdigit())
        # Secret cue first: after "OTP is", even an amount-looking "10.1" is a secret.
        if self._secret(chain) and len(digits) >= cfg.min_secret_digits:
            if len(digits) >= cfg.min_id_digits:
                self._out.entity(*classify_digits(digits))
            else:
                self._out.entity(EntityKind.SECRET)
            return
        if len(chain) == 1 and chain[0].composed:
            group = chain[0]
            if len(digits) > cfg.max_quantity_digits:
                self._out.entity(*classify_digits(digits))
            else:
                self._out.quantity(group.digits, group.value, currency)
            return
        if len(digits) >= cfg.min_id_digits:
            self._out.entity(*classify_digits(digits))
            return
        if len(chain) == 1:
            group = chain[0]
            shown = self._tokens[group.start].text if group.spoken_unit else group.digits
            self._out.quantity(shown, group.value, currency)
            return
        if all(not g.composed for g in chain):
            self._out.text(digits)
        else:
            self._out.text(" ".join(g.digits for g in chain))


def shield_text(raw: RawText, config: ShieldConfig) -> ShieldedTurn:
    """Redact a complete turn in one call (same result as any chunked feed)."""
    shield = TurnShield(config)
    shield.feed(raw)
    return shield.close()
