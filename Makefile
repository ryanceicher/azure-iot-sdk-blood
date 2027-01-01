.NOTPARALLEL:
.DELETE_ON_ERROR:
.DEFAULT_GOAL := help

PYTHON ?= python3
TOOLS := .venv/tools
RUFF ?= $(TOOLS)/bin/ruff
BLOOD_TOOL := $(PYTHON) -I -B -W error tools/blood_toolchain.py
PUBLICATION := $(PYTHON) -E -s -B -W error tools/publication.py

.PHONY: setup-worktree setup-blood sync-blood-skill doctor blood-check repository-check
.PHONY: help setup-tools install-hooks check docs-check repo-check tool-tests tools-check

help:
	@echo 'Requires Git 2.42+, Python 3.11+ with venv and GNU Make on Linux AMD64.'
	@echo 'make setup-worktree  Provision a trusted topic checkout and its shared hooks'
	@echo 'make setup-tools  Install pinned tooling in $(TOOLS)'
	@echo 'make install-hooks  Enable local checks for this trusted clone and its worktrees'
	@echo 'make setup-blood  Install or verify the pinned Linux AMD64 release'
	@echo 'make doctor       Inspect the compiler, skill, Clang and linker'
	@echo 'make sync-blood-skill  Copy the verified official skill into this trusted worktree'
	@echo 'make check        Check the repository and run the isolated Blood smoke test'
	@echo 'make blood-check  Verify the toolchain and run a generated release application'
	@echo 'make repo-check   Check staged files only'
	@echo 'make docs-check   Check staged links, issue forms and the PR template'

setup-worktree: setup-tools setup-blood sync-blood-skill install-hooks doctor

setup-tools:
	$(PYTHON) -m venv $(TOOLS)
	$(TOOLS)/bin/python -m pip install --only-binary=:all: --require-hashes -r tools/requirements-lint.txt
	$(PUBLICATION) setup

install-hooks:
	$(PYTHON) -E -s -B -W error tools/hooks.py install

setup-blood:
	$(BLOOD_TOOL) setup

sync-blood-skill:
	$(BLOOD_TOOL) sync

doctor:
	$(BLOOD_TOOL) doctor

blood-check:
	$(BLOOD_TOOL) smoke

check: repository-check blood-check

repository-check: repo-check docs-check tool-tests tools-check

docs-check:
	$(TOOLS)/bin/python -E -s -B -W error tools/docs.py

repo-check:
	$(PUBLICATION) index
	$(PYTHON) -I -B -W error tools/repo.py

tool-tests:
	$(PYTHON) -I -B -W error -m unittest discover -s tests

tools-check:
	@command -v "$(RUFF)" >/dev/null || { echo 'Run make setup-tools to install Ruff.' >&2; exit 1; }
	$(RUFF) check tools tests
	$(RUFF) format --check tools tests
