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
