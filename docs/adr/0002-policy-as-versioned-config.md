# ADR 0002: policy as versioned YAML, rules as registered classes

**Status:** accepted (Phase 2)

**Context.** Compliance rules change (calling hours, a new disclosure, a new phrase). The spec
also disqualifies hard-coded or over-fitted logic, and the defense may ask for a live change.

**Decision.** Every threshold, phrase list, severity, decision and source lives in
`policies/v<N>.yaml`, parsed into typed msgspec structs that reject unknown keys and report every
mistake by name (`core/policy.py`). Behaviour lives in rule classes registered by id
(`@register`), one per rule, built from the policy. A policy file is never edited after it is
scored on a test pack: changes go into a new version whose header lists them, and
`tests/unit/test_policy.py` checks each version differs from the previous one only there.

**Consequences.** "Calling hours 09:00-18:00" is a one-line YAML change; a new rule is one class
plus a YAML entry. The audit trail of detection quality is the version history (v1 frozen before
held-out; v2-v4 listed in `docs/AI_LOG.md` and scored in `docs/EVAL.md`). The cost: the phrase
lexicon is explicit and finite; what it does not describe, it does not see (measured on blind
packs).
