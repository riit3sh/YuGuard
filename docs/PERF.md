# Performance log

Every figure here is read from a committed file in `docs/bench/` (named in each row). Method:
measure a baseline, profile, change only a named hotspot, re-measure. Means over repeats with
95% t-intervals; latency is the time of `ShardEngine.process` per frame (agent turns: on the
frame that ends the turn).

## Setup and its limits
Laptop, Windows 11, CPython 3.12.14, 4 physical / 8 logical cores at 2.1 GHz, "Balanced" power
plan, other desktop applications open (an IDE and a browser used about 1.6 cores at idle).
Workers were on CPU only 44% of their wall time in both full runs below (CPU time / wall time,
summed over workers), so wall-clock figures here are pessimistic and noisy; CPU per call and
latency percentiles are the more stable comparisons. Small runs are noisier still: repeated
audits of the same 1 250-call input sometimes took several times longer, and in those repeats
the workers' **CPU time** for identical work rose 3-5x as well, so the slowdown is the host
(clock scaling, shared hyperthreads), not waiting in YuGuard. Input: 100 000 simulated dev calls,
2 205 080 frames (333 MiB JSONL), seed 20261206, generated once and cached.

## Full benchmark (`make bench`: 100 000 calls, 8 workers, 5 repeats)

| | baseline `cdfd04f` | after 2 changes `008fb0b` |
|---|---|---|
| file | `baseline-cdfd04fa000d.json` | `perf2-008fb0b3cd2d.json` |
| calls/s | 371 [296, 446] | 487 [444, 531] |
| wall time per 100k calls, s | 275 [224, 326] | 206 [186, 226] |
| CPU ms per call | 9.18 [7.68, 10.68] | 6.91 [6.50, 7.32] |
| frame latency p50 / p99, us | 142 / 6 617 | 115 / 5 498 |
| agent-turn latency p50 / p95 / p99, us | 328 / 3 558 / 10 033 | 264 / 2 836 / 8 965 |
| read / engine / write share of measured time | 0.23 / 0.75 / 0.02 | 0.19 / 0.79 / 0.02 |
| peak RSS per worker, MiB | 42.7 | 52.6 |

Throughput +31% in means (the intervals just touch); CPU per call and median latencies improve
with non-overlapping intervals. Peak RSS rose by 10 MiB per worker: the per-worker call-id to
shard table (change 2). The 90 s target for 100k calls is **not met on this machine**.

## Changes

| # | Commit | Hotspot (profile) | Change | Measured |
|---|---|---|---|---|
| 1 | `79e3d60` | `pii_shield._is_run_word`: first by own time, 11.1 of 147 s; `_word_piece` 56.7 s cumulative (`profile-8fe706a42c24.txt`) | one pass over subtokens, numeric check by set lookup (no enum hashing), ASCII fast paths in `normalize_word` and the all-caps check | profile total 148.6 -> 126.9 s, `_word_piece` 56.7 -> 30.5 s (`profile-79e3d603a3b4.txt`); 20k-call bench, 4 workers: CPU per call 7.35 -> 6.26 ms, wall unchanged (`quick-010e399c11a9.json`, `quick-79e3d603a3b4.json`) |
| 2 | `008fb0b` | `engine.shard_of` (blake2b per line), 3.0 s per 220k lines on one shard; every worker routes every line, so N workers pay it N times | shard computed once per call id per worker | route + shard 2.6 -> 1.2 us per line (microbenchmark, 500k lines, in the commit message); full bench above |

| 3 | `8f24d87` | the intent classifier (Phase 5): scikit-learn `predict_proba` per undecided turn, 1 746.6 of 1 872.1 s for 89 113 turns, 93% (`profile-8898c09cc0e3.txt`; per-call input validation and sparse-matrix set-up, not arithmetic) | `core/scoring.LinearCharScorer`: the fitted TF-IDF (char_wb 2-5, sublinear tf, L2) and logistic weights exported once, scored in pure Python; `tests/unit/test_scorer_parity.py` checks probabilities against scikit-learn within 1e-9 on 800 calls' turns and generated text | scoring 1 746.6 -> 58.2 s, profile total 1 872.1 -> 163.4 s (`profile-5a72fe6e9644.txt`; lexicon only before the classifier: 126.9 s) |

The full benchmark above predates the classifier; it was not re-run with it (time). The classifier
costs one compiled-scorer call per agent or customer turn the lexicon leaves undecided: from the
profiles, 163.4 s vs 126.9 s on one shard, about 29% more CPU per call.

Behaviour is unchanged by changes 1 and 2: `tests/unit/test_perf_equivalence.py` compares the rewritten
functions with the previous code on generated words; I2, I3, I8 cover the routing.

## Tried and not kept
- `lexicon.TokenView.of` (6.7 s own time in both profiles): rewriting the per-token loop as
  column-wise comprehensions measured 28.1 vs 28.1 us per turn. About 10 us of it is the regex
  itself. Reverted, not committed.

## Where the time goes now (`profile-79e3d603a3b4.txt`, one shard, 10k calls)
Shield feed 37.6 s of 126.9 s cumulative; turn completion 50.3 s (intent tagging 20.3, of which
tokenizing 11.6; audit chaining 11.1). Under several workers, every worker still decodes the
call id of every input line (about 1 us per line).

## `make run` sample size
`make run` simulates and audits 2 000 calls from each blind pack + 500 dev calls (`RUN_CALLS`;
until `0183362`: 5 000 + 1 250, whose cold run took 177 s on the development laptop, too close to
the limit; until `58870cb`: 5 000 held-out + 1 250 dev); `make eval` runs 20 000 per blind and held-out pack +
5 000 dev for the reported scores. The larger sample did not fit the 3-minute cold-run limit on the
development laptop (image build included), although GitHub's Linux runner ran it easily; the
measurements are in the message of commit `b7be132`. The full 100k-call figures come only from
`make bench`.
