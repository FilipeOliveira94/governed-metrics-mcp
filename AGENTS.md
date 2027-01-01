# governed-metrics-mcp

An MCP server that gives AI agents governed metrics from the BioGuardia Gold lakehouse of the [Open Data Platform](https://github.com/FilipeOliveira94/open-data-platform) (ODP), instead of free SQL. The agent picks a metric, dimensions and a time range; the server validates the request, has MetricFlow write the SQL, runs it read-only on Trino, and answers with the data's as-of time. `docs/CONTEXT.md` is the project brief.

## Rules

These are hard rules. Every change keeps them, and `.claude/review-checklist.md` has the review form.

1. No tool accepts SQL. One exception, outside the server: the evaluation harness (`evals/harness/`) has a SQL tool for the text-to-SQL baseline. It is never part of the server, and every other rule holds for it.
2. Gold only: BioGuardia Gold schemas (`bioguardia_*`) through the read-only catalog. Never Bronze, Silver, other Gold schemas or the `odp-evaluation` bucket.
3. Aggregates only: no row or location about a person, no free text.
4. Every query has a time range, row limit, timeout and, on Trino, a scan limit. A refusal says how to narrow the question. One exception: the server's own check of which filter values exist has no time range, because the zone and species tables have no date; it looks up at most 20 values and keeps the other limits. The harness's SQL tool has no time range; it keeps the row limit, timeout and scan limit.
5. Every answer carries its as-of time. Missing or stale data is reported.
6. The audit log records time, tool, metric, dimensions, grain, duration, outcome (with the refusal's rule), manifest build id and which fields held a name off the allowlist; never that name, filter values, rows or secrets.
7. Published numbers come from a recorded run with model, date and question set (with its hash).

## Data and access

- Data: BioGuardia Gold only (synthetic). Metric definitions live in ODP's dbt project (`dbt/models/bioguardia_*/semantic.yml`, ODP-140); this repo never defines metrics of its own.
- Manifests: every ODP Gold build publishes `manifest.json`, `semantic_manifest.json` and `run.json` to the MinIO bucket `odp-dbt-artifacts` (`latest/` and `runs/<stamp>__<label>/`; ODP `docs/architecture/dbt-artifacts.md`).
- Trino: `https://localhost:8443`, user `governed-metrics-mcp`, catalog `iceberg_readonly`, `SELECT` on `bioguardia_*` only. The password and CA certificate live in `~/.config/odp/trino/governed-metrics-mcp/`; read them from there, never copy them into the repo, a config file, argv or a log (ODP `docs/architecture/trino-access.md`).
- The semantic manifest names catalog `iceberg`; the server queries `iceberg_readonly`.
- CI uses a small DuckDB sample of synthetic BioGuardia Gold aggregates. No LLM, keys or platform in CI.

## Architecture

```text
MCP client -> server -> policy (allowlist, limits, audit) -> MetricFlow SQL -> Trino -> BioGuardia Gold
                                                         \-> live store <- consumer <- Kafka (v0.2)
```

Layout: `src/governed_metrics_mcp/{server,policy,semantic,live}`, `sample/`, `evals/`, `tests/`, `docs/`. Add a folder when the first issue needs it.

## Stack

Python 3.13 with uv. Official MCP Python SDK 2.x (`MCPServer`), transport stdio. MetricFlow pinned to the version ODP's dbt lock uses. Decisions with reasons are in `docs/decisions/`.

## Commands

| Command | Does |
| --- | --- |
| `uv sync` | Install |
| `uv run ruff check . && uv run ruff format --check .` | Lint and format check |
| `uv run pytest` | Unit, policy and tool-contract tests on DuckDB |
| `make demo` | Answer the v0.1 demo question from `sample/`, without the platform |
| `make release-check` | Run before a release: fails when the newest full evaluation run is lower than an earlier one on the same questions |

Tests that need the ODP Compose stack are marked `integration` and run by hand, never in CI.

## Planning

When writing an issue or a plan:

- When the issue settles pieces that parallel issues share, list each file those issues will edit.
- When the acceptance says "every call", name the layer where a call starts, so that the docs promise no more than the MCP SDK lets the server see.
- When the work takes a date or a flag from another project's table, say when that table is written relative to the data it describes.
- Before sorting metrics by when their data arrives, read in ODP's docs when each mart's rows arrive.

## Agent workflow

Language, size and risk, review gates and model policy: `~/.agents/claude/workflow.md` (repo `FilipeOliveira94/agent-config`).

- **Profile:** reviewed
- **Language:** English for everything
- **Framework:** epics
- **ID prefix:** GMM
- **Hi areas:** query-policy, published-numbers, personal-data, secrets, agent-ci
- **Hi risk here:** `query-policy`: a path around the allowlist or limits. `published-numbers`: metric results, expected answers or published accuracy (editing expected answers is Hi even when only tests change). `personal-data`: a person's data in a result or log. `secrets`: the Trino password and certificate, and LLM API keys. `agent-ci`: agent rules, review gates, CI workflows.
- **Epics:** `metric-tools`, `query-policy`, `live-state`, `evals`
- **Extra reviewers:** none
- **Skip review:** none
- **Model exceptions:** none
- **OpenAI project access:** approved
- **Actions minutes:** public (free)
- **Shared resources:** the Open Data Platform Compose stack (one checkout at a time)
