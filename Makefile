# Entry point for development, checks and the container image.
SHELL := /bin/bash
.DEFAULT_GOAL := help

ENGINE ?= $(shell command -v podman > /dev/null && echo podman || echo docker)
IMAGE ?= relief-anything:dev
# A new value rebuilds the layer with the operating system updates.
SECURITY_REFRESH ?= $(shell date +%F)
PLAYWRIGHT := playwright==1.63.0
# Only podman needs to be told to keep the HEALTHCHECK.
BUILD_FLAGS = $(if $(filter podman,$(ENGINE)),--format docker)
# Own sources for the coding rules; vendored libraries are excluded.
SOURCES = $(shell git ls-files -- '*.py' '*.js' '*.sh' ':!:*/vendor/*' ':!:.github/qa/*')
export PYTHONDONTWRITEBYTECODE := 1

.PHONY: help setup lint qa test ui-check run image smoke scan

help: ## list the targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | sed -E 's/:.*## /\t/'

setup: ## install the locked environment
	uv sync --locked

lint: ## ruff
	uv run ruff check .

qa: lint ## ruff and the coding rules
	python3 .github/qa/qa-precheck.py . $(SOURCES)
	python3 .github/qa/comment-runs.py $(filter-out %/lang/de.js %/lang/en.js,$(filter %.py %.js,$(SOURCES)))

test: ## all tests
	uv run pytest

ui-check: ## browser check of the interface; CHROMIUM=/path uses an installed one
	uv run --with $(PLAYWRIGHT) python tests/web/ui_check.py --out build/ui \
		$(if $(CHROMIUM),--chromium $(CHROMIUM))

run: ## web interface on http://127.0.0.1:8000
	uv run relief-anything serve

image: ## build the container image
	$(ENGINE) build $(BUILD_FLAGS) --build-arg SECURITY_REFRESH=$(SECURITY_REFRESH) \
		-t $(IMAGE) .

smoke: ## run the built image hardened and convert one example
	bash docker/smoke.sh $(IMAGE) $(ENGINE)

scan: ## scan the built image; fixable vulnerabilities fail
	bash docker/scan.sh $(IMAGE) $(ENGINE)
