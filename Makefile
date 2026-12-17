# One entry point for every task. Every Python command runs with the project's
# own interpreter (.venv), never whatever `python` your shell happens to have.

PYTHON ?= python3
VENV   := .venv
PY     := $(VENV)/bin/python
DATASET ?= m5
ROUND ?= 2
SPLIT ?= validation

.DEFAULT_GOAL := help
.PHONY: help setup lock doctor db migrate stop download load-m5 load-cord decide-docs regress-docs export-regressions names-analysis receipts-collect receipts-eval finance-world finance-evidence finance-restore-evidence real-run world-sidecar agent-design agent-score agent-report agent-seeds consistency-seeds model-seeds expected-seeds evidence-design evidence-score evidence-report evidence-damage-design evidence-damage-score evidence-damage-report entity-design entity-score entity-report letters-local stp-simulate stp-frontier stp-fresh stp-status forecast-design forecast-score forecast-publish prophet-design prophet-score lost-gate-score lost-second-look promo-score promo-publish drift-design drift-dev drift-watch drift-fresh codes-baselines codes-prompted setup-lora codes-lora codes-hybrid codes-paired codes-report corrections-design corrections-score reconcile eval-recon load-fatura train-router eval-router route-docs learn-rules extract-docs eval-extract vlm-dev eval-cascade vlm-collect routing-estimate routing-calibration routing-holdout test api web up demo-snapshot demo-upload public-snapshot public-snapshot-check public-build live-api live-samples live-lock live-seed live-check dbt-setup dbt-lock dbt dbt-docs phoenix phoenix-stop stream-setup stream-up stream-stop live-features-run on-demand-latency on-demand-forecast on-demand-fixes evals-setup evals-lock judge-dataset judge-dev judge-score

help:  ## List commands
	@grep -E '^[a-z0-9-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-14s %s\n", $$1, $$2}'

$(PY):
	@$(PYTHON) -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else "Python 3.10+ is required; run: make setup PYTHON=python3.12")'
	$(PYTHON) -m venv $(VENV)

.env:
	cp .env.example .env
	@echo "Created .env from .env.example"

setup: $(PY) .env  ## Create .venv, install the exact locked packages, create .env
	$(PY) -m pip install --quiet --upgrade pip
	$(PY) -m pip install --quiet -r requirements.lock
	$(PY) -m pip install --quiet --no-deps -e .
	@echo "Setup done. Next: make db"

lock:  ## Re-resolve requirements.lock (needs uv), then run tests on Python 3.10 and 3.12
	bash scripts/lock.sh

doctor:  ## Check every prerequisite and print fixes
	@if [ -x $(PY) ]; then $(PY) -m cpgos.doctor; else $(PYTHON) -m cpgos.doctor; fi

db: .env  ## Start Docker (Colima) and Postgres, then apply migrations
	bash scripts/dev_db.sh
	$(MAKE) migrate

migrate: $(PY)  ## Apply database migrations
	$(PY) -m cpgos.db

stop:  ## Stop Postgres (data is kept)
	docker compose stop db

download: $(PY)  ## Download a dataset: make download DATASET=m5
	$(PY) scripts/download_data.py $(DATASET)

load-m5: $(PY)  ## Load real M5: daily to Parquet, weekly to Postgres
	$(PY) scripts/load_data.py m5

finance-world: $(PY)  ## Build the real-anchored financial world on loaded M5 (once per database)
	$(PY) scripts/finance.py world

finance-evidence: $(PY)  ## Make deduction evidence realistically imperfect (an overlay; records untouched)
	$(PY) scripts/finance.py evidence

finance-restore-evidence: $(PY)  ## Repair records altered by evidence-1.0.0 (rebuilds the world in a temp database to compare)
	$(PY) scripts/finance.py restore-evidence

real-run:  ## Every real-database step in order (no model spend: replay only); output saved in local_runs/
	bash scripts/real_run.sh

world-sidecar: $(PY)  ## Build and score the current world generator in a side database (main database untouched; FRESH=1 rebuilds it)
	FRESH=$(FRESH) $(PY) scripts/sidecar_world.py

agent-design: $(PY)  ## Phase 3 agent on California only: where it differs from the engine, with the truth (rerunnable)
	$(PY) scripts/finance.py agent-design

agent-score: $(PY)  ## Phase 3 agent scored once on Texas and Wisconsin per agent version; saves cases and reasoning
	$(PY) scripts/finance.py agent-score

agent-report: $(PY)  ## Print the latest stored agent report again (no scoring)
	$(PY) scripts/finance.py agent-report

evidence-design: $(PY)  ## Evidence retrieval (123) on California only: top-5 hit rate, BM25 vs embeddings vs hybrid (rerunnable)
	$(PY) scripts/finance.py evidence-design

evidence-score: $(PY)  ## Evidence retrieval (123) scored once on Texas and Wisconsin per retriever version (needs Ollama for embeddings)
	$(PY) scripts/finance.py evidence-score

evidence-report: $(PY)  ## Print the latest stored evidence-retrieval report again (no scoring)
	$(PY) scripts/finance.py evidence-report

evidence-damage-design: $(PY)  ## Evidence retrieval on damaged claims (125), California only: exact join vs BM25 vs fuzzy vs hybrid (rerunnable)
	$(PY) scripts/finance.py evidence-damage-design

evidence-damage-score: $(PY)  ## Evidence retrieval on damaged claims (125) scored once on Texas and Wisconsin per method version
	$(PY) scripts/finance.py evidence-damage-score

evidence-damage-report: $(PY)  ## Print the latest stored evidence-damage report again (no scoring)
	$(PY) scripts/finance.py evidence-damage-report

entity-design: $(PY)  ## Entity reconciliation (129): exact vs normalized vs n-gram vs embedding on dev variants (rerunnable)
	$(PY) scripts/finance.py entity-design

entity-score: $(PY)  ## Entity reconciliation (129) scored once on held-out name/code variants per method version
	$(PY) scripts/finance.py entity-score

entity-report: $(PY)  ## Print the latest stored entity-reconciliation report again (no scoring)
	$(PY) scripts/finance.py entity-report

letters-local: $(PY)  ## Local model ($0) drafts dispute and request letters; only drafts whose every number traces are used (LIMIT=n)
	LIMIT=$(LIMIT) $(PY) scripts/finance.py letters-local

stp-simulate: $(PY)  ## Addition 11: replay the world's cash lines with the error budget (healthy, silent fault, bad release)
	$(PY) scripts/stp.py simulate

stp-frontier: $(PY)  ## Addition 11: 200 rolls per scenario at audit rates 1/5/10/20% on the main world; picks the rate by a fixed rule
	$(PY) scripts/stp.py frontier

stp-fresh: $(PY)  ## Addition 11: the picked audit rate, scored once on 8 fresh worlds (seeds 201-208)
	$(PY) scripts/stp.py fresh

forecast-design: $(PY)  ## Phase 5: demand forecasting backtests on 4 development origins (real M5, 30,490 series)
	$(PY) scripts/forecast.py design

forecast-score: $(PY)  ## Phase 5: the frozen forecaster scored once on the last 8 weeks (writes reports/)
	$(PY) scripts/forecast.py score

forecast-publish: $(PY)  ## Phase 5: precompute what the app shows (history, test weeks by method, next 8 weeks with an 80% range)
	$(PY) scripts/forecast.py publish

prophet-design: $(PY)  ## Prophet vs LightGBM (132) on a stratified 3,000-series sample, 4 development origins (rerunnable)
	$(PY) scripts/forecast_prophet.py design

prophet-score: $(PY)  ## Prophet vs LightGBM (132) scored once on the held-out final 8 weeks (writes reports/)
	$(PY) scripts/forecast_prophet.py score

lost-gate-score: $(PY)  ## Lost sales 1.1.0 (140): store-wide gap gate, scored once on new planted seeds 3-10
	$(PY) scripts/anomaly.py gate-score

lost-second-look: $(PY)  ## Lost sales 1.1.0 (140): old vs new on real weeks already used (a second look, not a score)
	$(PY) scripts/anomaly.py second-look

promo-score: $(PY)  ## Addition 10: can promotion lift be predicted? Scored once on the test weeks' real price cuts
	$(PY) scripts/promo.py score

promo-publish: $(PY)  ## Addition 10: publish every controlled price cut for the promotion planner
	$(PY) scripts/promo.py publish

drift-design: $(PY)  ## Phase 4: drift monitors: false alarms and how fast 5 changes are seen (WORLD=side: the generator-1.2 side world)
	WORLD=$(WORLD) $(PY) scripts/drift.py design

drift-dev: $(PY)  ## Phase 4: 8 development worlds (cached in local_runs/): 4 candidate monitor settings, one picked by a fixed rule
	$(PY) scripts/drift.py dev

drift-watch: $(PY)  ## Phase 4: run the drift monitors on live data and raise alarms (a cash alarm holds automatic posting)
	$(PY) scripts/drift.py watch

drift-fresh: $(PY)  ## Phase 4: drift monitors scored once on 8 fresh worlds (seeds 301-308) with unseen reason wordings
	$(PY) scripts/drift.py fresh

stp-status: $(PY)  ## Addition 11: each posting lane's reviews, errors, upper bound, and whether it may post
	$(PY) scripts/stp.py status

codes-baselines: $(PY)  ## Addition 12: keyword rules and n-gram Naive Bayes on seen and unseen reason phrasings
	$(PY) scripts/codes.py baselines

codes-prompted: $(PY)  ## Addition 12: the local model with category definitions only (Ollama, $0)
	$(PY) scripts/codes.py prompted

setup-lora: $(PY)  ## Install the LoRA training stack into .venv (torch, transformers, peft); not needed otherwise
	$(PY) -m pip install --quiet "torch>=2.4" "transformers>=4.45" "peft>=0.13" "accelerate>=0.34"

codes-lora: $(PY)  ## Addition 12: fine-tune Qwen2.5-0.5B with LoRA on this Mac ($0), then score it once
	@command -v ollama >/dev/null && ollama stop $${CPGOS_OLLAMA_MODEL:-qwen2.5vl:7b} 2>/dev/null; true   # free its memory first
	$(PY) scripts/codes_lora.py && $(PY) scripts/codes.py score-lora

codes-hybrid: $(PY)  ## Addition 12: Naive Bayes when confident, else the local model; scored on the second unseen set
	$(PY) scripts/codes.py hybrid

codes-paired: $(PY)  ## Addition 12: readers compared on the same unseen phrasings, exact paired test (replayed, $0)
	$(PY) scripts/codes.py paired

codes-report: $(PY)  ## Addition 12: every reader's score side by side
	$(PY) scripts/codes.py report

corrections-design: $(PY)  ## Decision 148: how the corrections rule was chosen, on the first unseen set only ($0)
	$(PY) scripts/learn_corrections.py design

corrections-score: $(PY)  ## Decision 148: the frozen corrections rule, once, on the second unseen set ($0)
	$(PY) scripts/learn_corrections.py score

agent-seeds: $(PY)  ## The frozen agent vs the engine on fresh worlds (SEEDS=8), claim by claim, exact paired test ($0)
	SEEDS=$(SEEDS) KEEP=$(KEEP) $(PY) scripts/agent_seeds.py

consistency-seeds: $(PY)  ## Engine with the invoice-consistency check (126) vs today's, fresh worlds (SEEDS=8), exact paired test ($0)
	SEEDS=$(SEEDS) KEEP=$(KEEP) $(PY) scripts/consistency_seeds.py

model-seeds: $(PY)  ## Model-chosen tool loop (127) vs today's fixed playbook, fresh worlds (SEEDS=2, slow: a local model), exact paired test ($0)
	SEEDS=$(SEEDS) KEEP=$(KEEP) $(PY) scripts/model_seeds.py

expected-seeds: $(PY)  ## Expected deductions from the plan (130): forecast-based flag vs today's engine, fresh ledgers (SEEDS=8) ($0)
	SEEDS=$(SEEDS) KEEP=$(KEEP) $(PY) scripts/expected_seeds.py

reconcile: $(PY)  ## Cash application + deduction validation, written by the engine role
	$(PY) scripts/finance.py reconcile

eval-recon: $(PY)  ## Replay both engines, score against the hidden answer key, store the report
	$(PY) scripts/finance.py evaluate

load-cord: $(PY)  ## Register CORD receipt photos, write their answer key, audit the labels (after make download DATASET=cord)
	$(PY) scripts/documents.py load-cord

receipts-collect: $(PY)  ## Local model reads CORD receipts (SPLIT=validation|test); prints no scores
	$(PY) scripts/documents.py receipts-collect --split $(SPLIT)

receipts-eval: $(PY)  ## Claude for receipts that do not add up, then score (SPLIT=validation|test)
	$(PY) scripts/documents.py receipts-eval --split $(SPLIT)

decide-docs: $(PY)  ## Store routing decisions for the review screens (ROUND=n holdout sample; replays recordings)
	$(PY) scripts/documents.py decide --split holdout --round $(ROUND)

regress-docs: $(PY)  ## Replay the routing rule on every value a person confirmed; fails if one is now accepted wrong
	$(PY) scripts/documents.py regress

export-regressions: $(PY)  ## Write confirmed FATURA values to tests/fixtures so the test suite replays them in CI
	$(PY) scripts/documents.py export-regressions

names-analysis: $(PY)  ## Rule 1.5 question on development rounds 1-4: accept names two models agree on? (no model calls)
	$(PY) scripts/documents.py names-analysis

load-fatura: $(PY)  ## Register FATURA invoices and write their answer key (after make download DATASET=fatura)
	$(PY) scripts/documents.py load-fatura

train-router: $(PY)  ## Learn layout fingerprints; choose grid and threshold on calibration layouts
	$(PY) scripts/documents.py train-router

eval-router: $(PY)  ## Score the frozen layout router once on held-out invoices
	$(PY) scripts/documents.py eval-router

route-docs: $(PY)  ## Route every document to a known layout or "new", as the engine role
	$(PY) scripts/documents.py route

learn-rules: $(PY)  ## Learn field areas and label vocabulary from the fit layouts
	$(PY) scripts/documents.py learn-rules

extract-docs: $(PY)  ## OCR + rules on every document not yet extracted (needs Tesseract)
	$(PY) scripts/documents.py extract

eval-extract: $(PY)  ## Score the frozen rules on known-layout test invoices and the holdout layouts (needs Tesseract)
	$(PY) scripts/documents.py eval-extract

vlm-dev: $(PY)  ## Local vision model (Ollama) on 20 dev invoices at two image scales (needs ollama serve)
	$(PY) scripts/documents.py vlm-dev

eval-cascade: $(PY)  ## Tier 1 + local model on fixed samples, scored (about 1.5 h first time; resumable)
	$(PY) scripts/documents.py eval-cascade

vlm-collect: $(PY)  ## Tier 1 + local model on fresh round-2 samples, no scores shown (about 1.5 h; resumable)
	$(PY) scripts/documents.py vlm-collect --round $(ROUND)

routing-estimate: $(PY)  ## How many Claude calls the routing steps need and what they cost (no calls)
	$(PY) scripts/documents.py routing-estimate

routing-calibration: $(PY)  ## Two-readers rule with Claude as third reader, on calibration invoices (paid, capped)
	$(PY) scripts/documents.py routing --split calibration

routing-holdout: $(PY)  ## The one-time final score on fresh holdout invoices (paid, capped)
	$(PY) scripts/documents.py routing --split holdout --round $(ROUND)

test: $(PY)  ## Run the backend tests (needs a reachable Postgres)
	$(PY) -m pytest

api: $(PY)  ## Run the API (port from .env, default 8100)
	bash scripts/serve.sh api

web:  ## Run the UI (port from .env, default 3100)
	bash scripts/serve.sh web

public-snapshot: $(PY)  ## Re-record every real API answer for the public read-only copy; lists changed files, prunes orphans (needs the database up)
	$(PY) scripts/public_snapshot.py

public-snapshot-check: $(PY)  ## Write nothing; fail if any recorded public answer differs from the live API (needs the database up)
	$(PY) scripts/public_snapshot.py --check

public-build:  ## Build the public read-only copy locally into .public-build/out (as GitHub Pages will)
	bash scripts/build_public.sh public-snapshot /cpg-intelligence-os

live-api: $(PY)  ## Run the live upload-to-match API on port 8200 against your local database (docs/decisions.md 145)
	CPGOS_LIVE_ORIGINS=http://localhost:3100 $(VENV)/bin/uvicorn cpgos.api.live:app --port 8200

live-samples: $(PY)  ## Rebuild cpgos/live_samples.json (sample invoices and their simulated payments) from public-snapshot/
	$(PY) scripts/live.py samples

live-lock:  ## Re-resolve deploy/live/requirements.lock (the live API image) within requirements.lock (needs uv)
	uv pip compile deploy/live/requirements.in --python-version 3.12 --python-platform x86_64-unknown-linux-gnu -q --custom-compile-command "make live-lock" -o deploy/live/requirements.lock

live-seed: $(PY)  ## Set up the hosted database: LIVE_DATABASE_URL='postgresql://...' make live-seed
	@test -n "$$LIVE_DATABASE_URL" || { echo "Set LIVE_DATABASE_URL to the hosted database's connection string"; exit 1; }
	$(PY) scripts/live.py seed --to "$$LIVE_DATABASE_URL"

live-check: $(PY)  ## Send every sample to a running live API and print what it read and matched: LIVE_API_URL=https://... make live-check
	$(PY) scripts/live.py check --api "$${LIVE_API_URL:-http://localhost:8200}"

demo-snapshot: $(PY)  ## Package the public demo's data into local_runs/demo/ (refuses non-shareable datasets; uploads nothing)
	$(PY) scripts/demo_snapshot.py

demo-upload:  ## Upload local_runs/demo/ to a PRIVATE Hugging Face dataset: make demo-upload REPO=your-hf-name/cpg-os-demo-data
	@test -n "$(REPO)" || { echo "Usage: make demo-upload REPO=your-hf-name/cpg-os-demo-data"; exit 1; }
	@case "$(REPO)" in hf_*) echo "REFUSED: that looks like an access token, not a username. Revoke it at huggingface.co/settings/tokens, then use REPO=your-username/cpg-os-demo-data (run: .venv/bin/hf auth whoami)"; exit 1;; esac
	$(PY) -m pip install --quiet "huggingface_hub>=0.30,<2"
	$(PY) -c "from huggingface_hub import HfApi; a = HfApi(); a.create_repo('$(REPO)', repo_type='dataset', private=True, exist_ok=True); assert a.repo_info('$(REPO)', repo_type='dataset').private, 'refusing: repo is public'; a.upload_folder(folder_path='local_runs/demo', repo_id='$(REPO)', repo_type='dataset')"

up: $(PY)  ## Run the API and the UI together from one window (Ctrl+C stops both; API log in local_runs/api.log)
	bash scripts/serve.sh up

dbt-setup:  ## Create .venv-dbt with the exact dbt versions in requirements-dbt.lock (dbt never enters the app's .venv)
	$(PYTHON) -m venv .venv-dbt
	.venv-dbt/bin/pip install --quiet --upgrade pip
	.venv-dbt/bin/pip install --quiet -r requirements-dbt.lock

dbt-lock:  ## Re-resolve requirements-dbt.lock (needs uv)
	uv pip compile dbt/requirements.in --universal --python-version 3.10 --no-header -q -o requirements-dbt.lock

dbt: $(PY)  ## Build every dbt model and run every dbt test on the project database, as cpgos_analytics (134)
	$(PY) -m cpgos.analytics build

dbt-docs: $(PY)  ## dbt docs generate, then rewrite the lineage graph in docs/dbt.md (134)
	$(PY) -m cpgos.analytics docs

phoenix:  ## Start the self-hosted trace viewer on http://127.0.0.1:6006; trace with CPGOS_TRACING=phoenix (135)
	docker compose --profile tracing up -d phoenix
	@echo "Phoenix: http://127.0.0.1:6006  Trace a run with: CPGOS_TRACING=phoenix make <target>"

phoenix-stop:  ## Stop the trace viewer (its data is kept)
	docker compose --profile tracing stop phoenix

stream-setup: $(PY)  ## Install the stream client (requirements-stream.lock) for live store features (decision 151)
	$(PY) -m pip install --quiet -r requirements-stream.lock

stream-up:  ## Start the local Redpanda broker (opt-in, 127.0.0.1:19092)
	docker compose --profile streaming up -d --wait redpanda

stream-stop:  ## Stop the local Redpanda broker
	docker compose --profile streaming stop redpanda

live-features-run: $(PY)  ## Decision 151 measured run: stream every POS week into a copy, check, report (once)
	$(PY) scripts/live_features_run.py

on-demand-latency: $(PY)  ## Decision 153: p50/p95 of the one-call feature fetch, normal, API slow, API down, cold (once; a database copy)
	caffeinate -i $(PY) scripts/on_demand_run.py latency

on-demand-forecast: $(PY)  ## Decision 153: does the holiday API feature improve the forecast? gbm-1.3.0 vs gbm-1.2.0, scored once
	caffeinate -i $(PY) scripts/on_demand_run.py forecast

on-demand-fixes: $(PY)  ## Decision 154: failed API calls per 500 with the API down, and the first call after warm-up (once; a copy)
	caffeinate -i $(PY) scripts/on_demand_run.py fixes

evals-setup:  ## Create .venv-evals with the exact TruLens versions in requirements-evals.lock (never in the app's .venv)
	$(PYTHON) -m venv .venv-evals
	.venv-evals/bin/pip install --quiet --upgrade pip
	.venv-evals/bin/pip install --quiet -r requirements-evals.lock

evals-lock:  ## Re-resolve requirements-evals.lock (needs uv)
	uv pip compile evals/requirements.in --universal --python-version 3.10 --no-header -q -o requirements-evals.lock

judge-dataset: $(PY)  ## Build the judge items (real recorded outputs + planted errors) for decision 135 (rerunnable)
	$(PY) -m cpgos.judge dataset

judge-dev: $(PY)  ## Outside judge on the development items only: a pipeline check, needs Ollama (rerunnable)
	$(PY) -m cpgos.judge run dev

judge-score: $(PY)  ## Outside judge vs our number check on the held-out items, once (writes reports/judge-1.0.0.json)
	$(PY) -m cpgos.judge score
