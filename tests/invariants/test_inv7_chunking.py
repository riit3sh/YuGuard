"""I7 Chunking invariance: any chunking of a turn yields identical redactions and violations.

Scope (docs/invariants.md): the PII shield's output (redacted text, entity tags, quantities) is a
function of the concatenated turn text only; and for whole calls, every decision, violation and
audited text is the same whether each turn arrives whole or split at arbitrary offsets. Only
frame seq numbers differ (more chunks use more seq numbers), so they are left out of the comparison.
"""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from tests.factories import ACCOUNT, CallBuilder, CallResult, run_call, shield, shield_chunks
from tests.strategies import (
    aadhaar_numbers,
    card_numbers,
    chunkings,
    render_digits,
    sentence_around,
    transcripts,
    turn_texts,
)
from yuguard.core.types import CallType, Speaker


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


def _project(result: CallResult) -> list[object]:
    """Everything observable except frame seq numbers."""
    decisions = [
        (d.speaker, d.turn, d.decision, [(v.rule_id, v.evidence, v.span, v.detail) for v in d.violations])
        for d in result.decisions
    ]
    audit = [(r.kind, r.speaker, r.turn, str(r.text), r.decision, r.detail) for r in result.audit]
    violations = [(v.rule_id, v.speaker, v.turn, v.evidence, v.span) for v in result.summary.violations]
    return [decisions, audit, violations, result.summary.escalation, result.summary.anomalies]


@given(
    st.data(),
    st.lists(st.tuples(st.sampled_from(list(Speaker)), turn_texts), min_size=1, max_size=8),
    st.sampled_from(list(CallType)),
)
def test_call_violations_any_chunking(
    data: st.DataObject, turns: list[tuple[Speaker, str]], call_type: CallType
) -> None:
    whole = CallBuilder(call_type=call_type, account=ACCOUNT)
    chunked = CallBuilder(call_type=call_type, account=ACCOUNT)
    for speaker, text in turns:
        whole.say(speaker, text)
        chunked.say(speaker, text, data.draw(chunkings(text)))
    assert _project(run_call(whole.end())) == _project(run_call(chunked.end()))
