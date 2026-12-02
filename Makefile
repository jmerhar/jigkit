.PHONY: install test test-js check-template coverage lint build release check clean

VENV := python/.venv

VENV := python/.venv

# help, devtools-update, coverage-tooling, node-modules and lockfile come from jmerhar/devtools;
# make fetches them on the first run and whenever devtools.toml changes.
.DEFAULT_GOAL := help
include .devtools/make/devtools.mk
.devtools/make/devtools.mk: devtools.toml bin/devtools-fetch.sh
	bin/devtools-fetch.sh

##@ Setup

install: venv ## Create the virtualenv and js/node_modules with everything the checks need
	python/.venv/bin/pip install --quiet --upgrade pip
	python/.venv/bin/pip install --quiet -e "python[dev,postgres]"
	$(MAKE) node-modules

##@ Checks

test: ## Run the Python suite (ARGS pass through to pytest)
	bin/test.sh $(ARGS)

test-js: ## Type-check the npm package and run its suite (ARGS pass through to Vitest)
	bin/test-js.sh $(ARGS)

coverage: ## Run both suites with coverage and print the summary CI gates on
	bin/coverage.sh --format md

lint: ## ruff (lint and format), ShellCheck, the lockfile's registry, one version everywhere
	bin/lint.sh
	$(MAKE) --no-print-directory check-python

check-template: ## Render the template into an application and run its checks and image
	bin/check-template.sh $(DIR)

check: lint coverage ## Everything (gate a commit on this)

##@ Releasing

build: ## Build the Python package into python/dist and check it
	bin/build.sh

release: ## Cut a release: make release V=X.Y.Z (commits and tags; pushing publishes)
	.devtools/bin/release.sh $(V)

##@ Housekeeping

clean: ## Remove test, coverage and build output
	rm -rf js/coverage js/dist python/htmlcov python/coverage.json python/coverage.xml python/.coverage* \
		python/junit python/.pytest_cache python/build python/dist .ruff_cache
