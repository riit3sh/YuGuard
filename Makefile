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
GIT_SHA   := $(shell git describe --always --dirty --abbrev=40 2>/dev/null || echo unknown)
PYTEST    := $(UV) run --frozen pytest

.PHONY: help setup lint fmt type test test-all run run-local check-submission ci clean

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
	docker run --name $(RUN_NAME) --network none $(IMAGE) run --out /app/out; \
	rm -rf out; docker cp $(RUN_NAME):/app/out ./out; \
	docker rm $(RUN_NAME) >/dev/null; \
	echo "make run: total $$(( $$(date +%s) - start )) s (build + run); outputs in ./out"

run-local: ## same pipeline without Docker (dev only)
	$(UV) run --frozen python -m yuguard run --out out

check-submission: ## SUBMISSION.md <= 800 words with header + 8 sections
	$(UV) run --frozen python scripts/check_submission.py SUBMISSION.md

ci: lint type test $(if $(wildcard SUBMISSION.md),check-submission) ## what CI runs (plus the docker job)

clean: ## remove caches and outputs
	rm -rf out .pytest_cache .mypy_cache .ruff_cache .hypothesis .coverage htmlcov
