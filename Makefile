# Repository tasks. GNU Make 3.81 compatible.

TERMS ?= $(shell git config --get guards.extraTerms)

.PHONY: help hooks guard-tree f2-test

help:
	@echo "Targets:"
	@echo "  hooks       install the git guards (set TERMS=<path> to name a private terms file)"
	@echo "  guard-tree  scan every tracked file with the guards"
	@echo "  f2-test     run the f2-closed-loop unit tests"

hooks:
	python3 tools/guards/check.py install $(if $(TERMS),--extra-terms $(TERMS),)

guard-tree:
	python3 tools/guards/check.py tree

f2-test:
	cd f2-closed-loop && uv run pytest -q -m "not slow and not stack"
