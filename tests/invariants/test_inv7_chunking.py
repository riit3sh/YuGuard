"""I7 Chunking invariance: any chunking of a turn yields identical redactions.

Scope (docs/invariants.md): the PII shield's output (redacted text, entity tags, quantities) is a
function of the concatenated turn text only. Rule violations are added to this invariant in
Phase 2/3, once rules consume shielded turns.
"""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from tests.factories import shield, shield_chunks
from tests.strategies import (
    aadhaar_numbers,
    card_numbers,
    chunkings,
    render_digits,
    sentence_around,
    transcripts,
)


def _assert_chunking_invariant(text: str, chunks: list[str]) -> None:
    assert "".join(chunks) == text
    whole = shield(text)
    streamed, emissions = shield_chunks(chunks)
    assert streamed == whole
    # The streamed pieces, joined, are exactly the final redacted text.
    assert " ".join(e for e in emissions if e) == str(streamed.text)


@given(st.data(), transcripts)
def test_transcript_vocabulary_any_chunking(data: st.DataObject, text: str) -> None:
    _assert_chunking_invariant(text, data.draw(chunkings(text)))


@given(st.data(), st.text(max_size=120))
def test_arbitrary_unicode_any_chunking(data: st.DataObject, text: str) -> None:
    _assert_chunking_invariant(text, data.draw(chunkings(text)))


@given(st.data(), st.one_of(card_numbers(), aadhaar_numbers()))
def test_pii_split_anywhere(data: st.DataObject, number: str) -> None:
    text = data.draw(sentence_around(data.draw(render_digits(number))))
    _assert_chunking_invariant(text, data.draw(chunkings(text)))


@given(st.text(alphabet="4 1-", min_size=1, max_size=200))
def test_one_char_per_chunk(text: str) -> None:
    _assert_chunking_invariant(text, list(text))
