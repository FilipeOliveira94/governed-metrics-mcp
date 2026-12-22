GOVERNED_METRICS_MANIFEST_DIR ?= $(CURDIR)/.artifacts/latest

.PHONY: fetch-manifest
fetch-manifest: ## Copy ODP's latest published manifest from its running MinIO
	uv run python scripts/fetch_manifest.py "$(GOVERNED_METRICS_MANIFEST_DIR)"
