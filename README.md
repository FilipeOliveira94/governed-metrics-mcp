# governed-metrics-mcp

An MCP server that lets AI agents ask for governed metrics instead of writing SQL. Agents pick from metrics defined in dbt; the server checks the request, generates the SQL with MetricFlow, runs it read-only, and returns the numbers with their as-of time. The data is BioGuardia, a synthetic environmental agency on the [Open Data Platform](https://github.com/FilipeOliveira94/open-data-platform).

**Status:** on the way to v0.1. The server lists its metrics (`list_metrics`) and shows the definition, SQL and Gold models behind a request (`explain_metric`); it does not answer numbers yet. Querying a metric works in the [test suite](tests/test_mcp_stdio.py) only, on synthetic data ([proof report](docs/proofs/v0.0.md)). The plan is in [ROADMAP.md](ROADMAP.md) and the brief in [docs/CONTEXT.md](docs/CONTEXT.md).

## Run the server

It reads the manifest files that the Open Data Platform publishes with each Gold build. With the platform's Compose stack running, copy the latest build to `.artifacts/latest/`:

```sh
make fetch-manifest
```

Then start the server on stdio, with a file for its audit log:

```sh
GOVERNED_METRICS_MANIFEST_DIR=.artifacts/latest \
GOVERNED_METRICS_AUDIT_LOG="$HOME/.local/state/governed-metrics-mcp/audit.jsonl" \
uv run python -m governed_metrics_mcp
```

An MCP client starts it from another folder, so give it absolute paths: the command `uv run --directory /path/to/governed-metrics-mcp python -m governed_metrics_mcp`, with `GOVERNED_METRICS_MANIFEST_DIR=/path/to/governed-metrics-mcp/.artifacts/latest` and an absolute path in `GOVERNED_METRICS_AUDIT_LOG`.

The server does not start when the manifest files are missing, invalid or from two different builds, when a metric definition reads anything outside BioGuardia Gold, or when it cannot open the audit log. The reason is on stderr. To pick up a newer build, fetch again and restart it.

## Audit log

Every tool call adds one JSON line to the file, whether it was answered, refused or failed:

```json
{"time":"2026-12-22T14:03:11.482Z","tool":"query_metric","metric":"bioguardia_patrol_minutes","dimensions":["zone__zone_code"],"grain":"hour","unlisted":[],"outcome":"refused","rule":"repeated-dimension","duration_ms":12,"build":"20261221T003732Z__r8"}
```

- `outcome` is `answered`, `refused` (with the `rule`) or `failed`. `build` is the platform build the metric definitions come from.
- `unlisted` names the fields (`tool`, `metric`, `dimensions`, `grain`) where the client sent a name the server does not know. The name itself is not logged.
- Dates, filters, results, SQL and secrets are never logged. Errors on stderr leave out their text for the same reason, and say only what type they are and where in the code they happened.
- Only the file's owner can read it. Several servers can write to the same file. Nothing rotates it; a line is about 300 bytes.
- If a line cannot be written, the client gets an error instead of the answer.
- No line is left by a message that the MCP SDK cannot read or rejects for a wrong protocol envelope, before any tool runs, or by a call in progress when the server is killed.
- After a full disk the file can hold a cut line, and two servers can leave an empty one: skip lines that are not JSON.

## Repository settings

Merged branches are deleted automatically:

```sh
gh api -X PATCH repos/FilipeOliveira94/governed-metrics-mcp -F delete_branch_on_merge=true
```

## License

Apache-2.0
