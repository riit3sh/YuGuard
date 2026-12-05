# ADR 0003: redact at the boundary, with sealed types and fail-closed rules

**Status:** accepted (Phase 1)

**Context.** Agents and customers speak card numbers, Aadhaar, PAN, OTPs, often split across
streaming chunks, spoken as words, or with separators. One leaked number in a log is a breach.

**Decision.** Raw text exists only as `RawText`, whose repr, str and format are masked, inside the
shield. Everything downstream takes `RedactedText`, which only the shield can construct; the
audit writer accepts only `AuditRecord` and re-checks at runtime. The shield is a streaming token
transducer: it emits only a safe prefix and holds back an unfinished numeric run, so any chunking
gives the same output (I7). Redaction is fail-closed: any non-amount digit run of `min_id_digits`
or more is redacted; after a secret cue word, runs of 3+ digits are. Luhn and Verhoeff only
choose the label (CARD, AADHAAR); they never un-redact.

**Consequences.** I1 holds by construction and is tested end to end. The cost: some harmless
numbers are redacted (a long reference number), and a short code with no cue word is kept, as an
amount would be; v2 added "code" and v4 "tpin", "ipin", "passkey" as cue words after held-out
and blind runs showed such misses (`docs/AI_LOG.md` #24).
