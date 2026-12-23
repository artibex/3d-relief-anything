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
PLAYWRIGHT := playwright==1.63.0
# Only podman needs to be told to keep the HEALTHCHECK.
BUILD_FLAGS = $(if $(filter podman,$(ENGINE)),--format docker) \
	$(AI_TARGET:%=--target %)
# Own sources for the coding rules; vendored libraries are excluded.
SOURCES = $(shell git ls-files -- '*.py' '*.js' '*.sh' ':!:*/vendor/*' ':!:.github/qa/*')
export PYTHONDONTWRITEBYTECODE := 1

.PHONY: help podman-socket up up-local down logs status update \
	setup lint qa test ui-check run image smoke scan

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

smoke: ## run the built image hardened and offline, convert one example
	bash docker/smoke.sh $(IMAGE) $(ENGINE) $(AI_TARGET)

scan: ## scan the built image; fixable vulnerabilities fail
	bash docker/scan.sh $(IMAGE) $(ENGINE)
