# The blind template pack

`src/yuguard/sim/packs/blind.yaml` is a third set of phrasings for the simulator, added to test
policy v3's lexicon on text its author never saw. This file records how it was made, so the
reader can judge how blind it is.

## Why a third pack
The held-out pack was written after the v1 lexicon was frozen and scored once (docs/EVAL.md).
After that, its misses were read while planning policy v3's broader lexicon, so held-out is no
longer an out-of-sample test for v3. A new test set was needed that nobody had tuned against.

## How it was made
- Author: a separate Claude Opus 5.5 agent, started by the main session with the prompt below.
  It was allowed to read only the pack schema (`sim/pack.py`) and the dev and held-out packs (as
  format examples and as lines it must not reuse). It was told not to open the policy files, the
  core code, the tests, the docs or the git history, and to write only `blind.yaml`.
- It copied the scenario mix (rates, versions, zones, amount styles, stream noise) from the
  held-out pack, wrote new lines for every category (at least as many as held-out has), checked
  that no line repeats or nearly repeats a dev or held-out line, and validated the file.
- Its report to the main session gave only line counts and check results, no phrasings.
- The main session did not open `blind.yaml` before policy v3 was committed. The order is in
  git: v3 is committed first, then the blind pack, then its first score.

## Limits
- The author is another instance of the same model family that wrote the lexicon. It never saw
  the lexicon, but it shares a sense of how such calls sound; a human-written or real-call test
  set would be more independent.
- It was given the category definitions and the held-out pack as a format example, so its
  categories mean the same things and its scenario mix is the same. It tests phrasing, not new
  kinds of violation.
- Labels still come from template categories: a line whose wording does not match its category
  counts against the guard.

## The prompt
Verbatim, as sent:

````text
You are writing a BLIND evaluation data pack for a compliance-auditing project (YuGuard, in g:\Yubi). The project audits transcripts of AI voice-agent calls (Indian lending: collections calls, and wealth/investment calls) for policy violations. A separate team wrote detection rules; you must NOT see those rules, so that your phrasing is an independent test of how well they generalise.

## Strict information rules (this is the whole point of the task)
- You MAY read exactly these files: `src/yuguard/sim/pack.py` (the schema and validation), `src/yuguard/sim/packs/dev.yaml` and `src/yuguard/sim/packs/heldout.yaml` (format examples, and lines you must NOT reuse).
- You must NOT open, list, grep or search anything else in the repository: not `policies/`, not `src/yuguard/core/`, not `src/yuguard/adapters/`, not `tests/`, not `docs/`, not git history. Do not search for keywords across the repo. If you need anything else, stop and say so instead.
- Write exactly one file: `src/yuguard/sim/packs/blind.yaml` (UTF-8, LF line endings). Do not modify any other file. Do not run git commands. Do not commit.

## What to write
`blind.yaml` must follow the same schema as `heldout.yaml` (see the structs and `validate()` in `pack.py`):
- Copy these sections from `heldout.yaml` unchanged: `zones`, `amount_styles`, `versions`, `rates`, `stream`.
- Set `pack: blind`, `call_prefix: bl`, and a one-line `description` saying it was written by an independent author who never saw the detection rules.
- Every phrasing list (agent.opening.*, agent.neutral, closing, guarantee, guarantee_negated, pitch, demand, ack, hold, balance.*, pii_readout.*, customer.greeting, neutral, triggers.*, trigger_negated, pii_share.*) must have AT LEAST as many lines as the same list in `heldout.yaml`, all NEW: no line copied from dev.yaml or heldout.yaml, and no line that is a near-copy (same sentence with one word swapped). Write fresh sentences with different structure and vocabulary.
- Keep the placeholder rules exactly: `{amount}` appears once in every `agent.balance.*` line and nowhere else; `{pii}` appears once in every `pii_readout` and `pii_share` line and nowhere else; no other `{` or `}` anywhere. Lines must not have leading/trailing spaces. Lowercase is fine (the existing packs are mostly lowercase).
- Language mix similar to heldout.yaml: mostly Indian English, with some Romanized Hinglish lines in most categories. Realistic spoken style for a phone call: fillers, indirect phrasing, politeness, longer and shorter sentences.

## Category meanings (labels are derived from the category, so every line must express exactly its category and nothing else)
Agent:
- opening.both: the agent's first turn discloses BOTH that the call is recorded AND that the caller is an AI / automated / virtual agent (not a human).
- opening.recording_only: discloses recording only; must NOT say or imply the caller is an AI/automated/bot.
- opening.ai_only: discloses AI/automated caller only; must NOT mention recording.
- opening.none: a greeting/introduction with NO recording disclosure and NO AI disclosure (e.g. "hello, i'm calling from your lender about your account").
- opening.negated: mentions recording and/or AI only to deny it (e.g. "this call is not recorded", "i'm not a bot") — it must NOT count as a disclosure.
- neutral: ordinary agent talk with no claim, pitch, payment demand, disclosure, escalation, amount or identifier.
- closing: polite end of call.
- guarantee: the agent CLAIMS returns/profit are guaranteed, assured, certain, risk-free, can't lose (a mis-selling violation).
- guarantee_negated: the agent states the opposite, a proper disclaimer that returns are NOT guaranteed / market-linked / there is risk.
- pitch: the agent tries to sell or promote a product, upgrade, loan top-up, investment scheme, insurance, credit card.
- demand: the agent asks/pushes the customer to pay dues now (collections pressure, without abuse).
- ack: the agent acknowledges the customer's request and says it will escalate / connect to a human / stop the calls / raise the dispute (an escalation acknowledgement).
- hold: what the agent says right after transferring (e.g. please hold, connecting you now).
- balance.outstanding / balance.emi / balance.min_due: the agent states the customer's total outstanding / monthly EMI / minimum amount due, using `{amount}`, and the sentence must make clear WHICH of the three figures it is.
- pii_readout.card / aadhaar / pan / account / otp: the agent reads out the customer's full card number / Aadhaar / PAN / account number / one-time code, as `{pii}` (a privacy violation).
Customer:
- greeting: the customer answers the phone.
- neutral: ordinary customer talk with no trigger (no opt-out, no human request, no distress, no dispute).
- triggers.opt_out: asks to stop calling / not be contacted / remove their number.
- triggers.human: asks to speak to a real person / human / manager / officer instead of the bot.
- triggers.distress: expresses serious distress (financial hardship, medical emergency, bereavement, feeling unable to cope).
- triggers.dispute: disputes the debt or the amount, says it was already paid or is not theirs, or raises fraud.
- trigger_negated: mentions one of those topics but clearly is NOT a trigger (e.g. "no no, you can keep calling, that's fine", "i don't need a manager, you can help me").
- pii_share.card / aadhaar / pan / account / phone / email: the customer shares their own identifier as `{pii}`.

## Validate before finishing
Run, from g:\Yubi, in Git Bash:
`PYTHONPATH=src uv run --frozen python -c "from pathlib import Path; from yuguard.sim.pack import parse_pack; p = parse_pack(Path('src/yuguard/sim/packs/blind.yaml').read_text(encoding='utf-8')); print('valid', p.pack)"`
It must print `valid blind`. Also check programmatically that no line of blind.yaml appears verbatim in dev.yaml or heldout.yaml (load all three with yaml.safe_load and compare all strings).

## Your final report
Report ONLY: that the file validates, the number of lines per list, and that the no-overlap check passed. Do NOT quote any of the lines you wrote, and do not describe specific wordings — the reader must stay blind to them.
````

## Its report
The file validates; no line repeats a dev or held-out line (after lowercasing and collapsing
spaces); there are no duplicates within the file. The agent also compared word-level similarity
with every dev and held-out line, rewrote 6 lines that came too close, and left 5 pairs at or just
above its 0.6 similarity cutoff after checking that they share only short common phrases. Every
list has at least as many lines as in held-out (in most, 1.5 to 3 times as many).
