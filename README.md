# governed-metrics-mcp

An MCP server that lets AI agents ask for governed metrics instead of writing SQL. Agents pick from metrics defined in dbt; the server checks the request, generates the SQL with MetricFlow, runs it read-only, and returns the numbers with their as-of time. The data is BioGuardia, a synthetic environmental agency on the [Open Data Platform](https://github.com/FilipeOliveira94/open-data-platform).

**Status:** on the way to v0.1. The server lists its metrics (`list_metrics`) and shows the definition, SQL and Gold models behind a request (`explain_metric`); it does not answer numbers yet. Querying a metric works in the [test suite](tests/test_mcp_stdio.py) only, on synthetic data ([proof report](docs/proofs/v0.0.md)). The plan is in [ROADMAP.md](ROADMAP.md) and the brief in [docs/CONTEXT.md](docs/CONTEXT.md).

## Run the server

It reads the manifest files that the Open Data Platform publishes with each Gold build. With the platform's Compose stack running, copy the latest build to `.artifacts/latest/`:

```sh
make fetch-manifest
```

Then start the server on stdio:

```sh
GOVERNED_METRICS_MANIFEST_DIR=.artifacts/latest uv run python -m governed_metrics_mcp
```

An MCP client starts it from another folder, so give it absolute paths: the command `uv run --directory /path/to/governed-metrics-mcp python -m governed_metrics_mcp`, with `GOVERNED_METRICS_MANIFEST_DIR=/path/to/governed-metrics-mcp/.artifacts/latest`.

The server does not start when the files are missing, invalid or from two different builds, or when a metric definition reads anything outside BioGuardia Gold. The reason is on stderr. To pick up a newer build, fetch again and restart it.

## Repository settings

Merged branches are deleted automatically:

```sh
gh api -X PATCH repos/FilipeOliveira94/governed-metrics-mcp -F delete_branch_on_merge=true
```

## License

Apache-2.0
