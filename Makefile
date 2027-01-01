.NOTPARALLEL:
.DELETE_ON_ERROR:
.DEFAULT_GOAL := help

PYTHON ?= python3
TOOLS := .venv/tools
RUFF ?= $(TOOLS)/bin/ruff
PUBLICATION := $(PYTHON) -E -s -B -W error tools/publication.py

.PHONY: help setup-tools install-hooks check docs-check repo-check tool-tests tools-check

help:
	@echo 'Requires Git 2.42+, Python 3.11+ with venv and GNU Make on Linux AMD64.'
	@echo 'make setup-tools  Install pinned tooling in $(TOOLS)'
	@echo 'make install-hooks  Enable local checks for this trusted clone and its worktrees'
	@echo 'make check        Check the Git index, run tooling tests and verify Python style'
	@echo 'make repo-check   Check staged files only'
	@echo 'make docs-check   Check staged links, issue forms and the PR template'

setup-tools:
	$(PYTHON) -m venv $(TOOLS)
	$(TOOLS)/bin/python -m pip install --only-binary=:all: --require-hashes -r tools/requirements-lint.txt
	$(PUBLICATION) setup

install-hooks:
	$(PYTHON) -E -s -B -W error tools/hooks.py install

check: repo-check docs-check tool-tests tools-check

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
