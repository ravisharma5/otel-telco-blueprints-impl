# Repository tasks. GNU Make 3.81 compatible.

TERMS ?= $(shell git config --get guards.extraTerms)

.PHONY: help hooks guard-tree f2-test f2-collections f2-test-cores f2-lint f2-test-stack \
	doctor f2-images f2-images-if-missing f2-up f2-down f2-replay f2-ci navigator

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
	@echo "  f2-lint     ansible-lint, the tape set check, and the report render check"
	@echo "  f2-test-stack   run the in-process stack tests"
	@echo "  doctor      check Podman, podman-compose, and uv"
	@echo "  f2-images   build the f2-services and f2-ee images"
	@echo "  f2-up / f2-down  start or stop the offline stack"
	@echo "  f2-replay   replay every tape in Podman and write the dated report"
	@echo "              (TAPES=<comma-separated paths> limits the run; OUT=<dir> sets the results folder)"
	@echo "  f2-ci       everything CI runs, in order"
	@echo "  navigator   open the playbooks in ansible-navigator with the f2-ee image (optional)"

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

# ------------------------------------------------------------ offline stack

F2_DIR := f2-closed-loop
COMPOSE ?= podman-compose
PODMAN ?= podman
OUT ?= $(CURDIR)/$(F2_DIR)/results
TAPES ?=
# Per-run secrets file; empty means gen_secrets picks $$RUNNER_TEMP or $$TMPDIR.
SECRETS ?=
F2_UP_TIMEOUT ?= 300
F2_SERVICES_IMAGE := localhost/f2-services:latest
F2_EE_IMAGE := localhost/f2-ee:latest
F2_RESULTS_VOLUME := f2-results
F2_EE_CONTEXT ?= $(if $(RUNNER_TEMP),$(RUNNER_TEMP),$(if $(TMPDIR),$(TMPDIR),/tmp))/f2-ee-context
# Long-running services, used when `up --wait` is unavailable or times out.
F2_STACK_SERVICES := tmf642 tmf621 tmf628 tmf639 device soc inbox audit \
	mcp-tmf642 mcp-tmf621 mcp-tmf628 mcp-tmf639 mcp-device mcp-classify mcp-action gateway runner

f2-lint:
	cd $(F2_DIR) && uv run ansible-lint --profile production ansible
	cd $(F2_DIR) && uv run python tools/gen_tapes.py --check
	cd $(F2_DIR) && uv run python -m harness.report --check

f2-test-stack:
	cd $(F2_DIR) && uv run pytest -q -m "stack and not slow"

doctor:
	@set -e; \
	if [ "$$(uname -s)" = "Darwin" ]; then \
		$(PODMAN) machine inspect --format '{{.State}}' 2>/dev/null | grep -q running \
			|| { echo "doctor: the Podman machine is not running (podman machine start)"; exit 1; }; \
	fi; \
	$(PODMAN) info >/dev/null 2>&1 || { echo "doctor: cannot reach Podman"; exit 1; }; \
	$(COMPOSE) --version 2>/dev/null | grep -q "podman-compose version 1.6.0" \
		|| { echo "doctor: need podman-compose 1.6.0 (uv tool install podman-compose==1.6.0)"; exit 1; }; \
	command -v uv >/dev/null || { echo "doctor: uv is missing"; exit 1; }; \
	command -v ansible-builder >/dev/null || echo "doctor: ansible-builder is missing (uv tool install ansible-builder==3.2.0); needed only to build f2-ee"; \
	echo "doctor: ok ($$($(PODMAN) --version), $$($(COMPOSE) --version | tail -1), $$(uv --version))"

f2-images:
	cd $(F2_DIR) && $(PODMAN) build -f Containerfile.services -t $(F2_SERVICES_IMAGE) .
	rm -rf $(F2_EE_CONTEXT)
	cd $(F2_DIR) && ansible-builder build -f ee/execution-environment.yml -t $(F2_EE_IMAGE) \
		--container-runtime podman --context $(F2_EE_CONTEXT)

f2-images-if-missing:
	@if $(PODMAN) image exists $(F2_SERVICES_IMAGE) && $(PODMAN) image exists $(F2_EE_IMAGE); then \
		echo "images present (make f2-images rebuilds them)"; \
	else $(MAKE) f2-images; fi

# f2-up leaves the stack running for manual checks; f2-down removes it.
f2-up: f2-images-if-missing
	@set -e; secrets=$$(python3 $(F2_DIR)/tools/gen_secrets.py $(SECRETS)); \
	echo "secrets: $$secrets (delete it after make f2-down)"; \
	cd $(F2_DIR) && F2_COMMIT=$$(git rev-parse HEAD) $(COMPOSE) --env-file $$secrets -f compose.yaml up -d --wait

f2-down:
	@secrets=$$(python3 $(F2_DIR)/tools/gen_secrets.py $(SECRETS)); \
	cd $(F2_DIR) && $(COMPOSE) --env-file $$secrets -f compose.yaml --profile replay down -v; rm -f $$secrets

# Replay every tape (or TAPES) in Podman and copy the results to OUT. Fails when
# the harness fails. The stack is always removed afterwards.
f2-replay: f2-images-if-missing
	@set -e; \
	secrets=$$(python3 $(F2_DIR)/tools/gen_secrets.py $(SECRETS)); \
	export F2_COMMIT=$$(git rev-parse HEAD) TAPES="$(TAPES)"; \
	cd $(F2_DIR); \
	compose="$(COMPOSE) --env-file $$secrets -f compose.yaml"; \
	cleanup() { $$compose --profile replay down -v >/dev/null 2>&1 || true; \
		$(PODMAN) rm -f f2-results-copy >/dev/null 2>&1 || true; rm -f "$$secrets"; }; \
	trap cleanup EXIT; \
	$$compose --profile replay down -v >/dev/null 2>&1 || true; \
	$(PODMAN) volume rm -f $(F2_RESULTS_VOLUME) >/dev/null 2>&1 || true; \
	started=$$(date +%s); \
	if ! python3 tools/run_with_timeout.py $(F2_UP_TIMEOUT) $$compose up -d --wait; then \
		echo "up --wait did not finish; starting the services without health waits (the harness polls /healthz)"; \
		$$compose up -d --no-deps $(F2_STACK_SERVICES); \
	fi; \
	echo "stack up in $$(( $$(date +%s) - started )) s"; \
	rc=0; $$compose --profile replay run --rm -T --no-deps harness || rc=$$?; \
	echo "replay finished in $$(( $$(date +%s) - started )) s (exit $$rc)"; \
	mkdir -p "$(OUT)"; \
	$(PODMAN) create --name f2-results-copy -v $(F2_RESULTS_VOLUME):/results $(F2_SERVICES_IMAGE) true >/dev/null; \
	$(PODMAN) cp f2-results-copy:/results/. "$(OUT)/"; \
	uv run python -c 'import sys; from pathlib import Path; from harness.report import write_index; write_index(Path(sys.argv[1]))' "$(OUT)"; \
	echo "results: $(OUT)"; \
	exit $$rc

f2-ci: f2-test f2-lint f2-test-cores f2-test-stack
	@set -e; out=$$(mktemp -d "$${RUNNER_TEMP:-$${TMPDIR:-/tmp}}/f2-ci-results.XXXXXX"); \
	$(MAKE) f2-replay OUT=$$out; \
	results=$$(ls -d $$out/????-??-??/results.json | tail -1); \
	cd $(F2_DIR) && uv run python -m harness.report --check --results $$results

# Optional: browse and run the playbooks in the execution environment. Not on
# the CI path.
navigator:
	cd $(F2_DIR)/ansible && ansible-navigator run gate.yml --eei $(F2_EE_IMAGE) --pp never --ce podman -m interactive
