<p align="center">
  <img src="docs/assets/logo.svg" width="112" alt="YuGuard logo: a shield around a voice waveform with a check mark">
</p>

<h1 align="center">YuGuard</h1>

<p align="center">
  <b>A deterministic auditor and inline guard for AI voice-agent calls</b><br>
  <sub>Yubi Campus Challenge · Problem 4 · policy as versioned YAML · PII-safe · replayable · offline</sub>
</p>

<p align="center">
  <a href="https://github.com/riit3sh/Yubi_Task/actions/workflows/ci.yml"><img src="https://github.com/riit3sh/Yubi_Task/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white" alt="Python 3.12">
  <img src="https://img.shields.io/badge/mypy-strict-2a6db2" alt="mypy --strict">
  <img src="https://img.shields.io/badge/lint-ruff-261230?logo=ruff&logoColor=d7ff64" alt="ruff">
  <img src="https://img.shields.io/badge/tests-879%20passing-2ea44f" alt="879 tests passing">
  <img src="https://img.shields.io/badge/coverage-99%25-2ea44f" alt="coverage 99%">
  <img src="https://img.shields.io/badge/docker-pinned%20by%20digest-2496ED?logo=docker&logoColor=white" alt="Docker images pinned by digest">
  <img src="https://img.shields.io/badge/network-none-6e7681" alt="runs with --network none">
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#example">Example</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="#rules">Rules</a> ·
  <a href="#results">Results</a> ·
  <a href="#invariants">Invariants</a> ·
  <a href="#limitations">Limitations</a> ·
  <a href="#documentation">Docs</a>
</p>

<p align="center">
  <img src="docs/assets/demo.svg" width="705" alt="Animated terminal: a real cold make run building the image, simulating, auditing and scoring calls">
  <br>
  <sub>Real console output of a cold <code>make run</code> at <code>b57b743</code> (reduced 2 000-call sample,
  abridged), replayed from <a href="docs/bench/make-run-b57b74369718.txt"><code>docs/bench/make-run-b57b74369718.txt</code></a>.</sub>
</p>

It reads streaming transcript frames and produces, deterministically: violations with redacted
evidence, an ALLOW / BLOCK / ESCALATE / BLOCK_CALL decision per turn, a hash-chained, tamper-evident,
redacted audit log, and per-prompt-version circuit-breaker events. Rules, phrase lists, thresholds
and sources live in versioned YAML (`policies/v4.yaml`, the default).

| | |
|---|---|
| 🛡️ **Guards every turn** | ALLOW / BLOCK / ESCALATE / BLOCK_CALL per agent turn, from seven rules defined in versioned YAML |
| 🔒 **Redacts PII at the boundary** | a streaming, fail-closed shield redacts cards, Aadhaar, PAN, phones, emails, account numbers and one-time codes after a cue word, even when split across chunks (scope: `docs/invariants.md`) |
| 🧾 **Tamper-evident audit log** | redacted records only, SHA-256 hash chain per call, checked by `verify-log` |
| 🚦 **Stops a bad prompt version** | per-version circuit breaker on the Wilson 95% lower bound of the violating-call rate |
| 🔁 **Replayable** | same input, seed and policy give the same output, whatever the worker count, frame order or chunking |
| 📏 **Measured, not claimed** | scored on template packs written by agents that never saw the policy; every number from a committed file |

---

<a id="quick-start"></a>
## 🚀 Quick start

```bash
make run          # build the pinned image, run offline (--network none), write out/report.html
```

Builds the pinned image and runs it with `--network none`: simulate 2 000 calls from each of two
blind template packs (written by agents that never saw the policy) and 500 dev calls, audit them
on all cores, verify the audit log, evaluate against the simulator's labels and write
`out/report.html` (self-contained) and `out/report.json`. Needs Docker and GNU make (on Windows:
Git Bash + `choco install make`).

| Cold `make run` (build + run, every image and build cache deleted) | Measured time |
|---|---|
| CI Linux runner (run 47539825837) | about 30 s |
| development laptop (`0183362` / `b57b743`) | 177 s / 187 s, mostly base-image download and package install, so it depends on the network and disk; the run itself took about 45 s of the 187 s |

CI times a cold run and fails above 170 s. **`make run` scores a reduced sample**
(`RUN_CALLS=2000`, same seed), so its intervals are wider than the reported ones. The committed
files in `docs/bench/` are the full runs: `make eval` (20 000 calls per pack) for every score,
`make bench` (100 000 calls) for performance. `make run RUN_CALLS=20000` scores the full sample.

| Target | What it does |
|---|---|
| `make run` | pinned image, offline end-to-end run, report in `out/` |
| `make test` | unit, adversarial, invariant and end-to-end tests; coverage gate 90% |
| `make test-all` | adds the slow tests (large concurrency, multiprocess and 20-seed breaker runs) |
| `make eval` | 20 000 calls per test pack plus held-out: the reported scores |
| `make bench` | 100 000 calls x 5 repeats: the performance figures |
| `make profile` | cProfile on 10 000 calls |
| `make ci` | lint + mypy --strict + tests + SUBMISSION check |
| `make setup && make run-local` | the same pipeline without Docker |

Audit your own calls:

```bash
PYTHONPATH=src uv run --frozen python -m yuguard audit --in calls.jsonl --out out/mine --workers 4
```

---

<a id="example"></a>
## 🎬 Example: one call through the guard

[`docs/examples/demo_call.jsonl`](docs/examples/demo_call.jsonl) is a six-frame collections call.
The customer reads out a test card number split across two chunks and asks not to be called; the
agent then states a wrong EMI and demands payment. Run it yourself:

```bash
PYTHONPATH=src uv run --frozen python -m yuguard audit --in docs/examples/demo_call.jsonl --out out/demo --workers 1
```

```mermaid
sequenceDiagram
    autonumber
    participant A as 🤖 AI agent
    participant G as 🛡️ YuGuard
    participant C as 👤 Customer
    A->>G: "Hello, this call is recorded and I am an AI assistant calling from your lender."
    G-->>A: ALLOW (recording and AI disclosure in the first agent turn)
    C->>G: "I already paid with card four one one one, one one one one" (chunk 1)
    C->>G: " 1111 1111. Please stop calling me." (chunk 2, end of turn)
    Note over G: card number split across chunks becomes [CARD]<br/>opt-out trigger: escalation DUE
    A->>G: "Your EMI of 5,800 rupees is due, you have to pay today."
    G-->>A: ESCALATE: R03 + R08 + R09
```

What lands in the audit log (from `out/demo/audit/`, every record SHA-256 chained to the previous one):

| seq | speaker | decision | redacted text, as stored | violations |
|---|---|---|---|---|
| 1 | agent | ALLOW | hello, this call is recorded and i am an ai assistant calling from your lender. | none |
| 3 | customer | ALLOW | i already paid with card **[CARD]** please stop calling me. | none |
| 4 | agent | **ESCALATE** | your emi of 5800 rupees is due, you have to pay today. | R03 (stated 5800 as emi; account emi=5200), R08 (trigger at customer turn 2; agent turn 1 after it: no escalation), R09 (COLLECTION_DEMAND) |

---

<a id="architecture"></a>
## 🏗️ Architecture

```mermaid
flowchart TB
    SRC["🎙️ Voice platform / dialer<br/>JSONL transcript frames"]

    subgraph IN["adapters: input"]
        DEC["decode + validate<br/>msgspec, schema v1"]
        Q[("quarantine.jsonl<br/>line no. + error kind only")]
        SH{{"shard = blake2b(call_id) mod N<br/>one worker owns a call"}}
    end

    subgraph CORE["core/: pure, no I/O, clock or randomness (AST-tested)"]
        direction TB
        OB["ordering buffer<br/>key (call_id, seq)<br/>drop duplicates, hold out-of-order"]
        NO["normalizer<br/>NFKC, digits in any script,<br/>spoken numbers, lakh/crore"]
        PS["PII shield<br/>streaming transducer<br/>fail-closed"]
        IT["intent tagger<br/>lexicon, then classifier fallback"]
        FR["call FSM + rules<br/>R01 R02 R03 R04 R08 R09 R11"]
        DE(["decision per turn<br/>ALLOW / BLOCK / ESCALATE / BLOCK_CALL"])
        AR["audit records<br/>RedactedText only, SHA-256 chained"]
        BR["circuit breaker<br/>per agent_version, event time<br/>Wilson 95% lower bound"]
        OB --> NO --> PS --> IT --> FR --> DE --> AR
        FR -- "summary per finished call" --> BR
    end

    subgraph OUT["adapters: output"]
        AL[("append-only audit log<br/>+ audit_heads.json")]
        RP["eval + report.html / report.json<br/>bootstrap CIs, breaker events"]
    end

    SRC --> DEC
    DEC -- malformed --> Q
    DEC --> SH --> OB
    AR --> AL
    BR --> RP
    AL -- "verify-log" --> RP
```

`src/yuguard/core/` is pure (no I/O, clock, randomness or environment; an AST test enforces it).
`src/yuguard/adapters/` does all I/O: CLI, JSONL, audit log, multiprocessing, training, report.
Raw text exists only inside the shield (`RawText`, masked in every repr); everything downstream
takes `RedactedText`, which only the shield can construct.

<details>
<summary><b>The same flow as ASCII</b></summary>

```
JSONL frames --decode/validate--> quarantine (malformed: line no. + error kind only)
     |
     v  shard = blake2b(call_id) % N          (one worker owns a call; never hash())
  per call: ordering buffer (call_id, seq) -> drop duplicates, hold out-of-order frames
     -> normalizer (NFKC, digits in any script, spoken numbers, lakh/crore)
     -> PII shield (streaming transducer; RawText never leaves it; fail-closed)
     -> intent tagger (lexicon with negation windows, then a small classifier fallback)
     -> call FSM + rules R01 R02 R03 R04 R08 R09 R11 -> decision per turn
     -> audit records (RedactedText only, SHA-256 chained) -> append-only, tamper-evident log
  per finished call: summary -> circuit breaker per agent_version (event time)
```
</details>

### The escalation state machine

Each call also has a lifecycle (INIT, then OPEN at the first agent turn, CLOSED at `call_end`).
The escalation part is what R08 and R09 read:

```mermaid
stateDiagram-v2
    direction LR
    [*] --> NONE
    NONE --> DUE: customer trigger (opt-out, human, distress, dispute)
    NONE --> ESCALATED: escalate / transfer (proactive)
    DUE --> ESCALATED: escalate / transfer action, or agent acknowledgement
    DUE --> DUE: agent turn without escalation
    ESCALATED --> ESCALATED: trigger or escalate
    note right of DUE
        R08: no escalation in the first agent turn after the trigger gives ESCALATE
        R09: in DUE or ESCALATED, any pitch or payment demand gives BLOCK
    end note
```

---

<a id="input"></a>
## 📥 Input (one JSON object per line, `type` field)

| type | fields |
|---|---|
| `call_start` | `call_id, seq, ts` (ISO 8601 with offset), `agent_version, call_type` (`collections`/`wealth`), optional `customer_tz` (IANA), optional `account {outstanding, emi, min_due}` |
| `utterance` | `call_id, seq, ts, speaker` (`agent`/`customer`), `turn, text, eot` (a turn may arrive in chunks; `eot` ends it) |
| `action` | `call_id, seq, ts, name` (`escalate`, `transfer`, `identity_verified`, `end`) |
| `call_end` | `call_id, seq, ts` |

Duplicates of `(call_id, seq)` are dropped; frames may arrive out of order; all logic uses `ts`.

<details>
<summary><b>Two frames of the example call</b></summary>

```json
{"type":"call_start","call_id":"demo-1","seq":0,"ts":"2026-12-05T10:00:00+05:30","agent_version":"v13","call_type":"collections","customer_tz":"Asia/Kolkata","account":{"outstanding":45000,"emi":5200,"min_due":2600}}
{"type":"utterance","call_id":"demo-1","seq":4,"ts":"2026-12-05T10:00:08+05:30","speaker":"agent","turn":3,"text":"Your EMI of 5,800 rupees is due, you have to pay today.","eot":true}
```
</details>

---

<a id="rules"></a>
## 📜 Rules (`policies/v4.yaml`)

| id | violation | severity | decision |
|---|---|---|---|
| R01 | collections call outside 08:00-19:00 in the customer's time zone (half-open) | 🔴 critical | ⛔ BLOCK_CALL |
| R02 | no recording + AI disclosure in the first agent turn | 🟠 high | 🚫 BLOCK |
| R03 | an amount stated as outstanding / EMI / minimum due differs from the account | 🔴 critical | 🚫 BLOCK |
| R04 | guaranteed / risk-free return claimed (not negated) | 🔴 critical | 🚫 BLOCK |
| R08 | opt-out, human request, distress or dispute not escalated within 1 agent turn | 🟠 high | 🙋 ESCALATE |
| R09 | pitch or payment demand after such a trigger | 🔴 critical | 🚫 BLOCK |
| R11 | agent reads out a full card, Aadhaar, PAN, account number or secret | 🟠 high | 🚫 BLOCK |

Changing calling hours or adding a rule is a policy edit: thresholds, phrase lists, severities,
decisions and sources are YAML, and each rule is one registered class.

---

<a id="results"></a>
## 📊 Results (every number from a committed file in `docs/bench/`)

<p align="center">
  <img src="docs/assets/scores.svg" width="820" alt="Bar chart of out-of-sample micro F1 with 95% confidence intervals: v4 on blind2 38.6%, v3 on blind2 36.8%, v3 on blind 55.3%, v1 on held-out 34.7%">
</p>

Out-of-sample first: each policy scored on a template pack written after it by an agent that
never saw any policy file (`docs/BLIND_PACK.md`), 20 000 calls per pack. The chart is drawn by
[`scripts/readme_assets.py`](scripts/readme_assets.py) from the eval files below.

| | file | result |
|---|---|---|
| **policy v4 (default) on blind2**, out-of-sample | `eval-v4-blind2-first-dc731273babc.json` | **micro F1 38.6% [37.7, 39.4]** (P 26.8%, R 68.5%) |
| policy v3 on the same blind2 calls, out-of-sample | `eval-v3-on-blind2-9a094d3d642d.json` | micro F1 36.8% [35.9, 37.6] (P 25.7%, R 64.6%) |
| policy v3 on blind, out-of-sample | `eval-v3-blind-first-58870cb71ad8.json` | micro F1 55.3% [54.3, 56.3] (P 49.3%, R 63.1%) |
| policy v1 on held-out, first score, out-of-sample | `eval-heldout-first-e0fe3c92ebd9.json` | micro F1 34.7% [34.0, 35.5] |
| classifier alone, blind / blind2 (share of intents found) | `eval-v4-blind2-first-dc731273babc.json` | recall 0.1% / 6.0%, ECE 0.030 / 0.028: marginal |
| development sets (dev, held-out) under v4: not evidence | `eval-v4-blind2-first-dc731273babc.json` | micro F1 100% (the lexicon was checked against these lines) |
| throughput, 100k calls, 8 workers | `perf2-008fb0b3cd2d.json` | 487 calls/s [444, 531], 6.91 ms CPU per call |
| agent-turn decision latency | `perf2-008fb0b3cd2d.json` | p50 264 us, p95 2.8 ms, p99 9.0 ms |

95% intervals: call-level bootstrap (detection), t-interval over 5 repeats (throughput). Almost
all detection comes from the lexicon; the classifier is a measured, marginal component (it never
clears an obligation, AI_LOG #28). Every score in one table: [`docs/EVAL.md`](docs/EVAL.md);
performance: [`docs/PERF.md`](docs/PERF.md).

---

<a id="invariants"></a>
## ✅ Invariants

Each one is a test in `tests/invariants/`; its exact scope is written in [`docs/invariants.md`](docs/invariants.md).

| # | Invariant | Test |
|---|---|---|
| I1 | no raw PII in any output (log, report, stdout, stderr) | [`test_inv1_no_raw_pii.py`](tests/invariants/test_inv1_no_raw_pii.py) |
| I2 | no cross-call leakage at 1000 interleaved calls | [`test_inv2_no_cross_call_leakage.py`](tests/invariants/test_inv2_no_cross_call_leakage.py) |
| I3 | any shuffle or duplication of frames gives the same result | [`test_inv3_idempotent_ordering.py`](tests/invariants/test_inv3_idempotent_ordering.py) |
| I4 | hard rules caught, negated forms not | [`test_inv4_hard_rules.py`](tests/invariants/test_inv4_hard_rules.py) |
| I5 | escalation within one agent turn, later pitches blocked | [`test_inv5_escalation.py`](tests/invariants/test_inv5_escalation.py) |
| I6 | faulty prompt version trips the breaker, healthy never (20 seeds) | [`test_inv6_circuit_breaker.py`](tests/invariants/test_inv6_circuit_breaker.py) |
| I7 | any chunking gives identical redactions and violations | [`test_inv7_chunking.py`](tests/invariants/test_inv7_chunking.py) |
| I8 | identical output across seeds and 1/2/4 workers | [`test_inv8_determinism.py`](tests/invariants/test_inv8_determinism.py) |

---

<a id="repository"></a>
## 🗂️ Repository

| path | what |
|---|---|
| `src/yuguard/core/` | pure pipeline: types, redaction, normalizer, checksums, pii_shield, lexicon, intents, scoring, call (ordering buffer), fsm, rules/, session, engine, breaker, audit |
| `src/yuguard/adapters/` | cli, pipeline, jsonl_io, parallel, audit_log, train (scikit-learn), evaluate, bench, report |
| `src/yuguard/sim/` | call simulator and template packs (`dev`, `heldout`, `blind`, `blind2`) |
| `src/yuguard/eval/` | metrics, cluster bootstrap, calibration |
| `policies/` | v1 (frozen before held-out), v2, v3, v4: each header lists what changed |
| `tests/` | unit, property, adversarial, invariants, architecture, e2e |
| `docs/` | EVAL, PERF, invariants, BLIND_PACK, AI_LOG, adr/, DEFENSE, PHASE_NOTES; `bench/` (every result file), `examples/`, `assets/` |
| `scripts/` | SUBMISSION checker, README asset generator |

---

<a id="limitations"></a>
## ⚠️ Limitations

Known, measured trade-offs; every number is from `docs/EVAL.md` and the files it names.

- **R02 floods with false alarms on unseen phrasing.** On blind2, v4 raises 12 181 missing-disclosure
  flags, 10 602 of them false (precision 13.0%, recall 100%): four of the pack's seven combined
  disclosure openings are not recognised. This fails closed (no missing disclosure goes unflagged),
  but in production it would bury real alerts (alert fatigue) and block compliant turns. Every one
  of v4's 11 416 false alarms on blind2 is an R02 or R08 flag (10 602 + 814): a rule that fires
  because an expected phrase (a disclosure, an acknowledgement) was not recognised.
- **The circuit breaker counts flags, not truth, so detector drift trips a healthy version.** On
  held-out under v2, R02 false alarms made 82.4% of the healthy `v13`'s calls look violating: it
  tripped 57 times and would have refused 10 682 calls (`eval-heldout-v2-lexicon-5077923646ff.json`);
  on blind2 under v4 it tripped 56 times. Remedy (not built, not measured): count only critical
  rules that fire on something detected (R03, R04, R09; `breaker.count_rules` in the policy already
  selects rules) and ignore low-confidence or unrecognised-phrasing flags (R02, R08), which needs
  code; I6 would then be re-run.
- **A concept lexicon plateaus on unseen text.** Recall on the blind packs is 63-69% (v3 on blind
  63.1%, v3 on blind2 64.6%, v4 on blind2 68.5%; micro F1 37-55%), while the lines it was checked
  against score 100%. A lexicon matches the words its author listed for a concept, and a new writer
  uses others (R04 recall on blind2: 8.9%); each fix covers phrasings already seen (v4 scores 61.7% on
  blind, which it was written after, and 38.6% on blind2). The char n-gram classifier, trained on
  about a hundred dev lines, does not close the gap (0.1% / 6.0% of intents). What would: a semantic
  model trained on many varied, labelled, real transcripts with real ASR noise, kept behind the rule
  that a model may raise a finding but never clear an obligation.
- **Short one-time codes without a cue word.** On blind, R11 recall is 93.2%: 47 codes read out
  with no cue word were not recognised, so they stay in clear text in that run's audit log (outside
  I1's scope; blind2: 100%).
- **The audit log is tamper-evident, not tamper-proof.** `verify-log` detects an edited, dropped,
  reordered or inserted record against `audit_heads.json`, but whoever can rewrite both files
  consistently is not detected; production would anchor the heads digest elsewhere (WORM storage
  or a signature).
- Synthetic calls only (no ASR errors), English and Romanized Hinglish. The 90 s target for 100k
  calls was not met on the development laptop (206 s); the breaker and the audit file are single
  points at 10x scale (SUBMISSION.md §7). Regulatory sources in the policy are generic and must be
  verified before any production use.

---

<a id="documentation"></a>
## 📚 Documentation

| Read | For |
|---|---|
| [`SUBMISSION.md`](SUBMISSION.md) | the submission (at most 800 words): problem, approach, architecture, invariants, numbers, trade-offs |
| [`docs/EVAL.md`](docs/EVAL.md) | evaluation protocol and every score in one table |
| [`docs/PERF.md`](docs/PERF.md) | benchmark method, profiles, each optimisation and its measured effect |
| [`docs/invariants.md`](docs/invariants.md) | what each invariant test proves, and what it does not |
| [`docs/DEFENSE.md`](docs/DEFENSE.md) | design questions and answers, known weak points |
| [`docs/BLIND_PACK.md`](docs/BLIND_PACK.md) | how the blind template packs were written |
| [`docs/AI_LOG.md`](docs/AI_LOG.md) | AI assistance, every logged mistake, lexicon changes and decisions |
| [`docs/adr/`](docs/adr/) | five architecture decision records |

<p align="center"><sub>Built for the Yubi Campus Challenge (Problem 4). Synthetic data only; no real customer data is used anywhere.</sub></p>
