# Entry point for development, checks and the container image.
SHELL := /bin/bash
.DEFAULT_GOAL := help

ENGINE ?= $(shell command -v podman > /dev/null && echo podman || echo docker)
# PHOTO_AI=1 selects the optional image with photo AI in every container command.
PHOTO_AI ?= 0
ifneq ($(filter-out 0 1,$(PHOTO_AI)),)
$(error PHOTO_AI must be 1 or 0, not "$(PHOTO_AI)")
endif
# Stage, tag suffix and smoke test mode of that image; empty without it.
AI_TARGET := $(if $(filter 1,$(PHOTO_AI)),photo-ai)
IMAGE ?= relief-anything:dev$(AI_TARGET:%=-%)
# Docker that needs root: make up ENGINE="sudo docker"
COMPOSE ?= $(ENGINE) compose
# The second file swaps the image and raises the memory limit.
ifdef AI_TARGET
override COMPOSE += -f docker-compose.yml -f docker-compose.photo-ai.yml
endif
SERVICE := relief-anything
# A new value rebuilds the layer with the operating system updates.
SECURITY_REFRESH ?= $(shell date +%F)
# Playwright is only needed for the browser check, so it is not locked.
PLAYWRIGHT := playwright==1.63.0
# PrusaSlicer for the slicer tests; a locally installed one wins.
SLICER_IMAGE ?= relief-prusaslicer:dev
# Where `make docs` writes the technical documentation.
DOCS_OUT ?= public
# Only podman needs to be told to keep the HEALTHCHECK.
BUILD_FLAGS = $(if $(filter podman,$(ENGINE)),--format docker) \
	$(AI_TARGET:%=--target %)
# Own sources for the coding rules; vendored libraries are excluded.
SOURCES = $(shell git ls-files -- '*.py' '*.js' '*.sh' ':!:*/vendor/*' ':!:.github/qa/*')
# The two techdoc files copied from another repository keep their own style.
COPIED := tools/techdoc/techdoc_workflows.py tools/techdoc/techdoc_yaml.py
CODE = $(filter-out $(COPIED),$(SOURCES))
export PYTHONDONTWRITEBYTECODE := 1

.PHONY: help podman-socket up up-local down logs status update \
	setup lint qa qa-shell qa-workflows qa-javascript test golden slicer-image \
	slicer-test ui-browser ui-check run docs image compose-check smoke scan

help: ## list the targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | sed -E 's/:.*## /\t/'

# Compose talks to podman through a socket that is often not started yet.
podman-socket:
	@if [ "$(ENGINE)" = podman ] && [ ! -S "$$XDG_RUNTIME_DIR/podman/podman.sock" ]; then \
		echo "Starting the podman socket of this user"; \
		systemctl --user start podman.socket; \
	fi

up: podman-socket ## start the app in the background with the published image
	$(COMPOSE) up -d --wait
	@echo "Open http://$$($(COMPOSE) port $(SERVICE) 8000)"

up-local: export RELIEF_IMAGE := $(IMAGE)
up-local: podman-socket image ## build the image from this checkout and start it
	$(COMPOSE) up -d --wait --no-build --pull never
	@echo "Open http://$$($(COMPOSE) port $(SERVICE) 8000)"

down: podman-socket ## stop the app; uploads and results stay in the volume
	$(COMPOSE) down

logs: podman-socket ## follow the log of the app
	$(COMPOSE) logs -f $(SERVICE)

status: podman-socket ## show whether the app is running and healthy
	$(COMPOSE) ps

update: podman-socket ## fetch the newest published image and restart
	$(COMPOSE) pull
	$(MAKE) up

setup: ## install the locked environment
	uv sync --locked

lint: ## ruff
	uv run ruff check .

qa: lint qa-shell qa-workflows qa-javascript ## all static checks
	python3 .github/qa/qa-precheck.py . $(CODE)
	python3 .github/qa/comment-runs.py $(filter-out %/lang/de.js %/lang/en.js,$(filter %.py %.js,$(CODE)))
	python3 tools/qa/layout.py .

# The checkers are pinned binaries; a failed download fails the target.
qa-shell: ## shellcheck
	tool=$$(bash tools/qa/fetch_tool.sh shellcheck) && \
		"$$tool" $(filter %.sh,$(SOURCES))

qa-workflows: ## actionlint, with shellcheck for the run steps
	tool=$$(bash tools/qa/fetch_tool.sh actionlint) && \
		shellcheck=$$(bash tools/qa/fetch_tool.sh shellcheck) && \
		"$$tool" -shellcheck "$$shellcheck"

qa-javascript: ## oxlint
	tool=$$(bash tools/qa/fetch_tool.sh oxlint) && \
		python3 tools/qa/lint_js.py "$$tool" $(filter %.js,$(SOURCES))

test: ## all tests
	uv run pytest

golden: ## renew the golden records after an intended change of the output
	uv run python tests/export/golden_renew.py

slicer-image: ## build the PrusaSlicer container of the slicer tests
	$(ENGINE) build -t $(SLICER_IMAGE) -f tools/prusaslicer.Containerfile tools

# The tests start the image with podman. Skips are listed with their reason.
slicer-test: ## slice the written files with real slicers
	command -v prusa-slicer > /dev/null || $(MAKE) slicer-image ENGINE=podman
	RELIEF_PRUSA_SLICER_IMAGE=$(SLICER_IMAGE) RELIEF_REQUIRE_PRUSA_SLICER=1 \
		uv run pytest -m slicer -rs

ui-browser: ## install the browser of ui-check; BROWSER_DEPS=--with-deps in CI
	uv run --with $(PLAYWRIGHT) playwright install $(BROWSER_DEPS) chromium

ui-check: ## browser check of the interface; CHROMIUM=/path uses an installed one
	uv run --with $(PLAYWRIGHT) python tests/web/ui_check.py --out build/ui \
		$(if $(CHROMIUM),--chromium $(CHROMIUM))

run: ## web interface on http://127.0.0.1:8000
	uv run relief-anything serve

docs: ## generated technical documentation into DOCS_OUT (default public/)
	python3 tools/techdoc/techdoc.py --out $(DOCS_OUT)

image: ## build the container image
	$(ENGINE) build $(BUILD_FLAGS) --build-arg SECURITY_REFRESH=$(SECURITY_REFRESH) \
		-t $(IMAGE) .

compose-check: podman-socket ## validate every compose file
	$(ENGINE) compose -f docker-compose.yml config -q
	$(ENGINE) compose -f docker-compose.yml -f docker-compose.photo-ai.yml config -q
	$(ENGINE) compose -f docs/examples/authelia/docker-compose.yml config -q
	$(ENGINE) compose -f docs/examples/nginx-authelia/docker-compose.yml config -q

smoke: ## run the built image hardened and offline, convert one example
	bash docker/smoke.sh $(IMAGE) $(ENGINE) $(AI_TARGET)

scan: ## scan the built image; fixable vulnerabilities fail. SBOM=file writes one
	bash docker/scan.sh $(IMAGE) $(ENGINE) $(SBOM)
