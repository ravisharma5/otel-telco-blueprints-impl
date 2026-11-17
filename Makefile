# Repository tasks. GNU Make 3.81 compatible.

TERMS ?= $(shell git config --get guards.extraTerms)

.PHONY: help hooks guard-tree f2-test f2-collections f2-test-cores

# ansible-core versions the job playbooks must pass on (AAP 2.5/2.6 EE floor,
# the locked dev version, and the newest core).
F2_CORES ?= 2.16.20 2.18.20 2.20.11

# python.org builds of Python on macOS ship without a CA bundle; fall back to
# the system bundle for ansible-galaxy when none is set.
F2_CA_FILE := $(if $(SSL_CERT_FILE),$(SSL_CERT_FILE),$(wildcard /etc/ssl/cert.pem))

help:
	@echo "Targets:"
	@echo "  hooks       install the git guards (set TERMS=<path> to name a private terms file)"
	@echo "  guard-tree  scan every tracked file with the guards"
	@echo "  f2-test     run the f2-closed-loop unit tests"
	@echo "  f2-collections  install the pinned Ansible collections next to the playbooks"
	@echo "  f2-test-cores   run the workflow tests on each ansible-core in F2_CORES"

hooks:
	python3 tools/guards/check.py install $(if $(TERMS),--extra-terms $(TERMS),)

guard-tree:
	python3 tools/guards/check.py tree

f2-test:
	cd f2-closed-loop && uv run pytest -q -m "not slow and not stack"

f2-collections:
	cd f2-closed-loop/ansible && $(if $(F2_CA_FILE),SSL_CERT_FILE=$(F2_CA_FILE) ,)uv run ansible-galaxy collection install -r collections/requirements.yml -p collections

f2-test-cores:
	@set -e; for v in $(F2_CORES); do \
		echo "== ansible-core $$v"; \
		(cd f2-closed-loop && F2_EXPECT_ANSIBLE_CORE=$$v uv run --with ansible-core==$$v pytest -q tests/workflow -m "not slow"); \
	done
