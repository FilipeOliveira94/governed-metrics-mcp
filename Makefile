GOVERNED_METRICS_MANIFEST_DIR ?= $(CURDIR)/.artifacts/latest

.PHONY: fetch-manifest
fetch-manifest: ## Copy ODP's latest published manifest from its running MinIO
	uv run python scripts/fetch_manifest.py "$(GOVERNED_METRICS_MANIFEST_DIR)"

.PHONY: export-sample
export-sample: fetch-manifest ## Write sample/ from the running Gold, read-only
	uv run python scripts/export_sample.py "$(GOVERNED_METRICS_MANIFEST_DIR)"

.PHONY: demo
demo: ## Answer the v0.1 demo question from sample/, without the platform
	uv run --locked python scripts/demo.py

# The limit counts every dry run made so far. 5 is also the most the harness accepts.
EVAL_MAX_USD ?= 5

.PHONY: eval-dry-run
eval-dry-run: ## Ask 5 evaluation questions on sample/; costs money, needs GOVERNED_METRICS_EVAL_API_KEY
	uv run --locked python evals/run.py dry --max-usd "$(EVAL_MAX_USD)"

.PHONY: release-check
release-check: ## Before a release: fail if the newest full evaluation run is lower than an earlier one
	uv run --locked python evals/run.py release-check
