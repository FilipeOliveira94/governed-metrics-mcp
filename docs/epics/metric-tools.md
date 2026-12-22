# Metric tools

Epic issue: [GMM-1](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/1) · Slug: `metric-tools`
Its issues are the epic issue's sub-issues on GitHub; this doc does not list them.

## Definition

The MCP tools an agent calls to find, query and explain governed metrics.

## Decisions

- 2026-12-21: Metric definitions come from ODP's BioGuardia semantic layer (ODP-140); this repo defines none. BioGuardia only, no Olist data. Transport stdio, official MCP Python SDK 2.x. (repository setup PR)
- 2026-12-22: MetricFlow writes the metric SQL ([ADR-0001](../decisions/0001-semantic-engine.md), GMM-5, GMM-6).
- 2026-12-22: The v0.0 `query_metric` is a proof with no request policy, row limit, timeout, audit log or gap report. No warehouse connection ships before GMM-8, GMM-9, GMM-10 and GMM-11 add them. (GMM-6)

## Reports

- [v0.0 proof](../proofs/v0.0.md): one governed metric over MCP, on DuckDB and Trino 484.

## User feedback

None yet.

## Contributing factors

- ODP publishes `semantic_manifest.json` per Gold build (ODP-139) and grants the `governed-metrics-mcp` Trino user `SELECT` on `iceberg_readonly.bioguardia_*` (ODP-141).
- The manifest names catalog `iceberg`; this server queries `iceberg_readonly`.
- ODP's dbt lock pins MetricFlow; this repo follows it.

## Limitations

- The data is synthetic and its history starts on 2026-11-26, with date gaps.
- Trino access control holds only on the machine that runs the ODP stack.

## Risks

- MetricFlow SQL may differ between DuckDB and Trino 484 (the proof checks it). `published-numbers` when a metric answers wrong.
