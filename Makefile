# Repository tasks. GNU Make 3.81 compatible.

TERMS ?= $(shell git config --get guards.extraTerms)

.PHONY: help hooks guard-tree closed-loop-test closed-loop-collections closed-loop-test-cores closed-loop-lint closed-loop-test-stack \
	doctor closed-loop-images closed-loop-images-if-missing closed-loop-up closed-loop-down closed-loop-replay closed-loop-ci navigator

# ansible-core versions the job playbooks must pass on (AAP 2.5/2.6 EE floor,
# the locked dev version, and the newest core).
CLOSED_LOOP_CORES ?= 2.16.20 2.18.20 2.20.11

# python.org builds of Python on macOS ship without a CA bundle; fall back to
# the system bundle for ansible-galaxy when none is set.
CLOSED_LOOP_CA_FILE := $(if $(SSL_CERT_FILE),$(SSL_CERT_FILE),$(wildcard /etc/ssl/cert.pem))

help:
	@echo "Targets:"
	@echo "  hooks                    install the git guards (set TERMS=<path> to name a private terms file)"
	@echo "  guard-tree               scan every tracked file with the guards"
	@echo "  closed-loop-test         run the closed-loop-incident-handling unit tests"
	@echo "  closed-loop-collections  install the pinned Ansible collections next to the playbooks"
	@echo "  closed-loop-test-cores   run the workflow tests on each ansible-core in CLOSED_LOOP_CORES"
	@echo "  closed-loop-lint         ansible-lint, the tape set check, and the report render check"
	@echo "  closed-loop-test-stack   run the in-process stack tests"
	@echo "  doctor                   check Podman, podman-compose, and uv"
	@echo "  closed-loop-images       build the closed-loop-services and closed-loop-ee images"
	@echo "  closed-loop-up / -down   start or stop the offline stack (closed-loop-up, closed-loop-down)"
	@echo "  closed-loop-replay       replay every tape in Podman and write the dated report"
	@echo "                           (TAPES=<comma-separated paths> limits the run; OUT=<dir> sets the results folder)"
	@echo "  closed-loop-ci           everything CI runs, in order"
	@echo "  navigator                open the playbooks in ansible-navigator with the closed-loop-ee image (optional)"

hooks:
	python3 tools/guards/check.py install $(if $(TERMS),--extra-terms $(TERMS),)

guard-tree:
	python3 tools/guards/check.py tree

closed-loop-test:
	cd closed-loop-incident-handling && uv run pytest -q -m "not slow and not stack"

closed-loop-collections:
	cd closed-loop-incident-handling/ansible && $(if $(CLOSED_LOOP_CA_FILE),SSL_CERT_FILE=$(CLOSED_LOOP_CA_FILE) ,)uv run ansible-galaxy collection install -r collections/requirements.yml -p collections

closed-loop-test-cores:
	@set -e; for v in $(CLOSED_LOOP_CORES); do \
		echo "== ansible-core $$v"; \
		(cd closed-loop-incident-handling && CLOSED_LOOP_EXPECT_ANSIBLE_CORE=$$v uv run --with ansible-core==$$v pytest -q tests/workflow -m "not slow"); \
	done

# ------------------------------------------------------------ offline stack

CLOSED_LOOP_DIR := closed-loop-incident-handling
COMPOSE ?= podman-compose
PODMAN ?= podman
OUT ?= $(CURDIR)/$(CLOSED_LOOP_DIR)/results
TAPES ?=
# Per-run secrets file; empty means gen_secrets picks $$RUNNER_TEMP or $$TMPDIR.
SECRETS ?=
CLOSED_LOOP_UP_TIMEOUT ?= 300
CLOSED_LOOP_SERVICES_IMAGE := localhost/closed-loop-services:latest
CLOSED_LOOP_EE_IMAGE := localhost/closed-loop-ee:latest
CLOSED_LOOP_RESULTS_VOLUME := closed-loop-results
CLOSED_LOOP_EE_CONTEXT ?= $(if $(RUNNER_TEMP),$(RUNNER_TEMP),$(if $(TMPDIR),$(TMPDIR),/tmp))/closed-loop-ee-context
# Long-running services, used when `up --wait` is unavailable or times out.
CLOSED_LOOP_STACK_SERVICES := tmf642 tmf621 tmf628 tmf639 device soc inbox audit \
	mcp-tmf642 mcp-tmf621 mcp-tmf628 mcp-tmf639 mcp-device mcp-classify mcp-action gateway runner

closed-loop-lint:
	cd $(CLOSED_LOOP_DIR) && uv run ansible-lint --profile production ansible
	cd $(CLOSED_LOOP_DIR) && uv run python tools/gen_tapes.py --check
	cd $(CLOSED_LOOP_DIR) && uv run python -m harness.report --check

closed-loop-test-stack:
	cd $(CLOSED_LOOP_DIR) && uv run pytest -q -m "stack and not slow"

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
	command -v ansible-builder >/dev/null || echo "doctor: ansible-builder is missing (uv tool install ansible-builder==3.2.0); needed only to build closed-loop-ee"; \
	echo "doctor: ok ($$($(PODMAN) --version), $$($(COMPOSE) --version | tail -1), $$(uv --version))"

closed-loop-images:
	cd $(CLOSED_LOOP_DIR) && $(PODMAN) build -f Containerfile.services -t $(CLOSED_LOOP_SERVICES_IMAGE) .
	rm -rf $(CLOSED_LOOP_EE_CONTEXT)
	cd $(CLOSED_LOOP_DIR) && ansible-builder build -f ee/execution-environment.yml -t $(CLOSED_LOOP_EE_IMAGE) \
		--container-runtime podman --context $(CLOSED_LOOP_EE_CONTEXT)

closed-loop-images-if-missing:
	@if $(PODMAN) image exists $(CLOSED_LOOP_SERVICES_IMAGE) && $(PODMAN) image exists $(CLOSED_LOOP_EE_IMAGE); then \
		echo "images present (make closed-loop-images rebuilds them)"; \
	else $(MAKE) closed-loop-images; fi

# closed-loop-up leaves the stack running for manual checks; closed-loop-down removes it.
closed-loop-up: closed-loop-images-if-missing
	@set -e; secrets=$$(python3 $(CLOSED_LOOP_DIR)/tools/gen_secrets.py $(SECRETS)); \
	echo "secrets: $$secrets (delete it after make closed-loop-down)"; \
	cd $(CLOSED_LOOP_DIR) && CLOSED_LOOP_COMMIT=$$(git rev-parse HEAD) $(COMPOSE) --env-file $$secrets -f compose.yaml up -d --wait

closed-loop-down:
	@secrets=$$(python3 $(CLOSED_LOOP_DIR)/tools/gen_secrets.py $(SECRETS)); \
	cd $(CLOSED_LOOP_DIR) && $(COMPOSE) --env-file $$secrets -f compose.yaml --profile replay down -v; rm -f $$secrets

# Replay every tape (or TAPES) in Podman and copy the results to OUT. Fails when
# the harness fails. The stack is always removed afterwards.
closed-loop-replay: closed-loop-images-if-missing
	@set -e; \
	secrets=$$(python3 $(CLOSED_LOOP_DIR)/tools/gen_secrets.py $(SECRETS)); \
	export CLOSED_LOOP_COMMIT=$$(git rev-parse HEAD) TAPES="$(TAPES)"; \
	cd $(CLOSED_LOOP_DIR); \
	compose="$(COMPOSE) --env-file $$secrets -f compose.yaml"; \
	cleanup() { $$compose --profile replay down -v >/dev/null 2>&1 || true; \
		$(PODMAN) rm -f closed-loop-results-copy >/dev/null 2>&1 || true; rm -f "$$secrets"; }; \
	trap cleanup EXIT; \
	$$compose --profile replay down -v >/dev/null 2>&1 || true; \
	$(PODMAN) volume rm -f $(CLOSED_LOOP_RESULTS_VOLUME) >/dev/null 2>&1 || true; \
	started=$$(date +%s); \
	if ! python3 tools/run_with_timeout.py $(CLOSED_LOOP_UP_TIMEOUT) $$compose up -d --wait; then \
		echo "up --wait did not finish; starting the services without health waits (the harness polls /healthz)"; \
		$$compose up -d --no-deps $(CLOSED_LOOP_STACK_SERVICES); \
	fi; \
	echo "stack up in $$(( $$(date +%s) - started )) s"; \
	rc=0; $$compose --profile replay run --rm -T --no-deps harness || rc=$$?; \
	echo "replay finished in $$(( $$(date +%s) - started )) s (exit $$rc)"; \
	mkdir -p "$(OUT)"; \
	$(PODMAN) create --name closed-loop-results-copy -v $(CLOSED_LOOP_RESULTS_VOLUME):/results $(CLOSED_LOOP_SERVICES_IMAGE) true >/dev/null; \
	$(PODMAN) cp closed-loop-results-copy:/results/. "$(OUT)/"; \
	uv run python -c 'import sys; from pathlib import Path; from harness.report import write_index; write_index(Path(sys.argv[1]))' "$(OUT)"; \
	echo "results: $(OUT)"; \
	exit $$rc

closed-loop-ci: closed-loop-test closed-loop-lint closed-loop-test-cores closed-loop-test-stack
	@set -e; out=$$(mktemp -d "$${RUNNER_TEMP:-$${TMPDIR:-/tmp}}/closed-loop-ci-results.XXXXXX"); \
	$(MAKE) closed-loop-replay OUT=$$out; \
	results=$$(ls -d $$out/????-??-??/results.json | tail -1); \
	cd $(CLOSED_LOOP_DIR) && uv run python -m harness.report --check --results $$results

# Optional: browse and run the playbooks in the execution environment. Not on
# the CI path.
navigator:
	cd $(CLOSED_LOOP_DIR)/ansible && ansible-navigator run gate.yml --eei $(CLOSED_LOOP_EE_IMAGE) --pp never --ce podman -m interactive
