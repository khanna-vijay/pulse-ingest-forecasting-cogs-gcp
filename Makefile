# Pulse offline reference kit. Every target here runs locally; nothing calls Google Cloud.
SEED ?= 1
UV   ?= uv

.PHONY: help install test lint demo scorecard clean

help:  ## list targets
	@grep -hE '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-10s %s\n", $$1, $$2}'

install:  ## create the virtualenv with dev tools
	$(UV) sync --group dev

test:  ## run the pytest suite
	$(UV) run pytest -q

lint:  ## ruff check
	$(UV) run ruff check .

demo:  ## generate a seeded universe, run sweep/forecast/backtest, print the scorecard
	$(UV) run pulse --seed $(SEED) generate
	$(UV) run pulse --seed $(SEED) sweep
	$(UV) run pulse --seed $(SEED) ask "Which renewals are breach risks?"
	$(UV) run pulse --seed $(SEED) scorecard

scorecard:  ## scorecard only (SEED=n)
	$(UV) run pulse --seed $(SEED) scorecard

clean:  ## remove caches
	rm -rf .pytest_cache .ruff_cache build dist *.egg-info
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
