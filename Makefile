PYTHON ?= python3
PY := .venv/bin/python

.PHONY: setup data run test deck explainer report all

setup:            ## create the virtualenv and install dependencies
	$(PYTHON) -m venv .venv && .venv/bin/pip install -q -r requirements-dev.txt
	@if command -v npm >/dev/null; then cd deck && npm install --silent; else echo "npm not found: skipping deck dependencies (only needed for make deck)"; fi

data:             ## regenerate the synthetic feeds (seeded, deterministic)
	$(PY) -m src.icengine.generate_data

run:              ## run one IC cycle: QC, payouts, reconciliation, Excel, dashboard
	$(PY) -m src.icengine.pipeline

test:
	$(PY) -m pytest -q

deck:             ## rebuild the interview deck from pipeline outputs
	cd deck && node build_deck.js

explainer:        ## render the rep explainer to PDF (needs Google Chrome)
	"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --no-pdf-header-footer \
	  --print-to-pdf="$(CURDIR)/docs/rep_explainer.pdf" "file://$(CURDIR)/docs/rep_explainer.html"

report:           ## build the full project report PDF from pipeline outputs (needs Google Chrome)
	$(PY) -m src.icengine.build_report

all: data run test deck report
