"""Token view of shielded text, plus phrase and co-occurrence matching with negation.

Shielded text is already normalized (NFKC, casefolded, single spaces), so tokenization is a
single regex: entity placeholders ("[CARD]"), numbers ("45000.50"), words (with inner
apostrophes, so "don't" stays one token), and clause-boundary punctuation. Matches never cross
a boundary token, and negation never looks across one.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from yuguard.core.policy import CooccurSpec, NegationConfig

RSQUO: Final = chr(0x2019)  # typographic apostrophe, folded to "'"
_WORD: Final = rf"[^\W_]+(?:['{RSQUO}][^\W_]+)*"
_TOKEN_RE: Final = re.compile(rf"\[[A-Z]+\]|\d+(?:[.,]\d+)*|{_WORD}|[.,!?;:]")
_PHRASE_RE: Final = re.compile(_WORD)
_BOUNDARY: Final = frozenset(".,!?;:")


def phrase_tokens(phrase: str) -> tuple[str, ...]:
    """Tokenize a lexicon phrase the same way turn text is tokenized (casefolded words)."""
    return tuple(t.replace(RSQUO, "'") for t in _PHRASE_RE.findall(phrase.casefold()))


@dataclass(frozen=True, slots=True)
class TokenView:
    """Tokens of one shielded turn with their character spans."""

    words: tuple[str, ...]
    starts: tuple[int, ...]
    ends: tuple[int, ...]
    boundary: tuple[bool, ...]

    @classmethod
    def of(cls, text: str) -> TokenView:
        words: list[str] = []
        starts: list[int] = []
        ends: list[int] = []
        boundary: list[bool] = []
        for m in _TOKEN_RE.finditer(text):
            tok = m.group()
            words.append(tok.replace(RSQUO, "'"))
            starts.append(m.start())
            ends.append(m.end())
            boundary.append(tok in _BOUNDARY)
        return cls(tuple(words), tuple(starts), tuple(ends), tuple(boundary))

    def __len__(self) -> int:
        return len(self.words)

    def index_at(self, char_pos: int) -> int | None:
        """Index of the token that starts at or contains ``char_pos``."""
        for i, (s, e) in enumerate(zip(self.starts, self.ends, strict=True)):
            if s <= char_pos < e:
                return i
        return None

    def char_span(self, first: int, last: int) -> tuple[int, int]:
        return self.starts[first], self.ends[last]


@dataclass(frozen=True, slots=True)
class Match:
    label: str
    first: int  # token index, inclusive
    last: int  # token index, inclusive
    cooccur: bool = False  # True: anchor/target pair, so a negator between them negates it


class PhraseMatcher:
    """Finds labelled phrases (contiguous tokens) and anchor/target co-occurrences."""

    def __init__(self) -> None:
        self._by_first: dict[str, list[tuple[tuple[str, ...], str]]] = {}
        self._cooccur: list[tuple[CooccurSpec, str]] = []

    def add_phrases(self, label: str, phrases: Iterable[str]) -> None:
        for phrase in phrases:
            toks = phrase_tokens(phrase)
            if toks:
                self._by_first.setdefault(toks[0], []).append((toks, label))
        for entries in self._by_first.values():
            entries.sort(key=lambda e: (-len(e[0]), e[1]))  # longest first, then label: deterministic

    def add_cooccur(self, label: str, specs: Iterable[CooccurSpec]) -> None:
        self._cooccur.extend((spec, label) for spec in specs)

    def find(self, view: TokenView) -> list[Match]:
        """All matches, in token order. Overlapping matches of different labels are all kept."""
        found: list[Match] = []
        words = view.words
        n = len(words)
        for i, w in enumerate(words):
            for toks, label in self._by_first.get(w, ()):
                end = i + len(toks)
                if end <= n and words[i:end] == toks:
                    found.append(Match(label, i, end - 1))
        for spec, label in self._cooccur:
            found.extend(_cooccur_matches(view, spec, label))
        found.sort(key=lambda m: (m.first, m.last, m.label, m.cooccur))
        return _dedupe(found)


def _cooccur_matches(view: TokenView, spec: CooccurSpec, label: str) -> list[Match]:
    out: list[Match] = []
    words, boundary = view.words, view.boundary
    for i, w in enumerate(words):
        if w not in spec.anchors:
            continue
        best: int | None = None
        for step in range(1, spec.window + 1):
            hit = False
            for j in (i - step, i + step):
                if 0 <= j < len(words) and words[j] in spec.targets and not _crosses(boundary, i, j):
                    best, hit = j, True
                    break
            if hit:
                break
        if best is not None:
            out.append(Match(label, min(i, best), max(i, best), cooccur=True))
    return out


def _crosses(boundary: tuple[bool, ...], a: int, b: int) -> bool:
    lo, hi = min(a, b), max(a, b)
    return any(boundary[lo + 1 : hi])


def _dedupe(matches: list[Match]) -> list[Match]:
    out: list[Match] = []
    for m in matches:  # sorted, so a phrase match precedes a co-occurrence on the same span
        if not out or (out[-1].label, out[-1].first, out[-1].last) != (m.label, m.first, m.last):
            out.append(m)
    return out


def is_negated(view: TokenView, match: Match, neg: NegationConfig) -> bool:
    """Negator before the match (English), after it (Hinglish), or inside it (co-occurrence).

    Windows stop at clause boundaries, so "No, returns are guaranteed" stays a claim.
    """
    words, boundary = view.words, view.boundary
    for k in range(match.first - 1, max(-1, match.first - 1 - neg.window_before), -1):
        if boundary[k]:
            break
        if words[k] in neg.before:
            return True
    for k in range(match.last + 1, min(len(words), match.last + 1 + neg.window_after)):
        if boundary[k]:
            break
        if words[k] in neg.after:
            return True
    if match.cooccur:
        for k in range(match.first + 1, match.last):
            if words[k] in neg.before or words[k] in neg.after:
                return True
    return False
