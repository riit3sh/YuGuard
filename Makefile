# YuGuard: the Makefile is the single interface (local, CI and graders).
# Windows: run from Git Bash with GNU make (choco install make) and Docker Desktop running.

SHELL := bash
.SHELLFLAGS := -eu -o pipefail -c
.DEFAULT_GOAL := help

# Stop Git Bash (MSYS) from rewriting container paths like /app/out into Windows paths.
export MSYS_NO_PATHCONV := 1

UV        ?= uv
IMAGE     ?= yuguard:local
RUN_NAME  ?= yuguard-run
# make run scores a reduced sample (calls per blind pack, dev a quarter) to fit the 3-minute limit;
# the reported scores come from make eval (20 000 per pack), performance from make bench.
RUN_CALLS ?= 2000
GIT_SHA   := $(shell git describe --always --dirty --abbrev=40 2>/dev/null || echo unknown)
PYTEST    := $(UV) run --frozen pytest
YUGUARD   := PYTHONPATH=src $(UV) run --frozen python -m yuguard

# Benchmark knobs (make bench LABEL=baseline); results land in docs/bench/<label>-<sha>.json.
LABEL        ?= dev
BENCH_CALLS  ?= 100000
BENCH_REPEATS ?= 5
WORKERS      ?=
PROFILE_CALLS ?= 10000
EVAL_CALLS   ?= 20000
EVAL_PACKS   ?= blind2,blind,heldout,dev

.PHONY: help setup lint fmt type test test-all run run-local bench eval profile classifier-cv check-submission ci clean

help: ## list targets
	@grep -E '^[a-zA-Z_-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-18s %s\n", $$1, $$2}'

setup: ## install the pinned environment from uv.lock
	$(UV) sync --frozen

lint: ## ruff lint + format check
	$(UV) run --frozen ruff check .
	$(UV) run --frozen ruff format --check .

fmt: ## apply ruff formatting and safe fixes
	$(UV) run --frozen ruff check --fix .
	$(UV) run --frozen ruff format .

type: ## mypy --strict on src and tests
	$(UV) run --frozen mypy

test: ## fast tests with coverage gate
	$(PYTEST) -m "not slow" --cov --cov-report=term --cov-fail-under=90

test-all: ## all tests including slow ones
	$(PYTEST) --cov --cov-report=term --cov-fail-under=90

run: ## build the pinned image and run end to end offline (<3 min cold); outputs land in ./out
	@start=$$(date +%s); \
	docker build --build-arg GIT_SHA=$(GIT_SHA) -t $(IMAGE) . ; \
	docker rm -f $(RUN_NAME) >/dev/null 2>&1 || true; \
	docker run --name $(RUN_NAME) --network none $(IMAGE) run --out /app/out --calls $(RUN_CALLS); \
	rm -rf out; docker cp $(RUN_NAME):/app/out ./out; \
	docker rm $(RUN_NAME) >/dev/null; \
	echo "make run: total $$(( $$(date +%s) - start )) s (build + run); outputs in ./out"

run-local: ## same pipeline without Docker (dev convenience)
	$(YUGUARD) run --out out --calls $(RUN_CALLS)

bench: ## 100k-call benchmark -> docs/bench/$(LABEL)-<sha>.json (the only source of perf numbers)
	$(YUGUARD) bench --label $(LABEL) --calls $(BENCH_CALLS) --repeats $(BENCH_REPEATS) $(if $(WORKERS),--workers $(WORKERS))

eval: ## blind2 + blind + held-out + dev evaluation (run's pipeline, no Docker) -> docs/bench/eval-$(LABEL)-<sha>.json
	$(YUGUARD) run --out out/eval --calls $(EVAL_CALLS) --packs $(EVAL_PACKS) $(if $(POLICY),--policy $(POLICY))
	mkdir -p docs/bench
	cp out/eval/report.json docs/bench/eval-$(LABEL)-$$(git rev-parse --short=12 HEAD).json

profile: ## cProfile of one shard on 10k calls -> docs/bench/profile-<sha>.txt
	$(YUGUARD) profile --calls $(PROFILE_CALLS)

classifier-cv: ## dev-only cross-validation of the intent classifier -> docs/bench/classifier-cv-<sha>.json
	$(YUGUARD) classifier-cv

check-submission: ## SUBMISSION.md <= 800 words with header + 8 sections
	$(UV) run --frozen python scripts/check_submission.py SUBMISSION.md

ci: lint type test $(if $(wildcard SUBMISSION.md),check-submission) ## what CI runs (plus the docker job)

clean: ## remove caches and outputs
	rm -rf out .pytest_cache .mypy_cache .ruff_cache .hypothesis .coverage htmlcov
