# ADR-0001: MetricFlow writes the metric SQL

- Status: Accepted, provisional. P4 (Trino 484) is pending on the stack, and P5 (MCP stdio) is pending in GMM-6. It becomes final when both pass.
- Date: 2026-12-21
- Issue: [GMM-5](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/5); evidence in [docs/proofs/v0.0.md](../proofs/v0.0.md)

## Context

The server answers metric requests from the metric definitions in ODP's dbt project (`semantic_manifest.json`, ODP-140). It must not define metrics of its own, and it must not accept SQL. Two ways to get from a definition to SQL:

1. MetricFlow, the engine those definitions are written for, used as a library.
2. A YAML registry of SQL templates in this repository, one per metric.

## Decision

Use MetricFlow 0.213.0, the version ODP's dbt lock pins, as a library. `src/governed_metrics_mcp/semantic/engine.py` does four things:

- Parses the published manifest.
- Moves its relations to catalog `iceberg_readonly`, and refuses any relation outside `iceberg.bioguardia_*`.
- Calls `MetricFlowEngine.explain()` through a `SqlClient` that cannot run SQL.
- Hands the SQL to the caller, who runs it on DuckDB (CI, sample) or Trino (platform).

No dbt-core at run time, no warehouse connection when writing SQL, only public MetricFlow names, and no patches.

Hour-grain metrics (the three patrol metrics) are refused unless the query groups by `metric_time__hour`. That avoids a MetricFlow range bug that would drop the last day's later hours (proof finding 1).

## Why

- The numbers come from the same definitions ODP checks live (ODP's `test_bioguardia_metrics_live.py`), so there is one source for each published number (rule 7).
- Ratios, averages, the semi-additive carbon stock and joins to dimension models are MetricFlow's work, with its own tests. Templates would re-implement each of them, per metric, by hand.
- The proof passed P1, P2, P3 and P6 with an adapter of 150 lines.

## Consequences

- `metricflow` is pinned exactly and moves only with ODP's dbt lock. A version change re-runs the proof tests.
- `MetricFlowEngine` is not a declared stable API. The adapter keeps the surface small (`create`, `explain`, `sql_statement.sql`), and the P6 test guards it.
- MetricFlow widens a time range to whole periods of the query's grain. Answers must state the range actually used (GMM-11).
- MetricFlow filters are SQL strings. GMM-8 must build them from allowlisted names and bound values, or not use them, to keep rule 1.
- The time box for the switch rule ends on 2026-12-23. If P4 fails on Trino 484 for a reason a pin does not fix by then, this ADR changes to the YAML registry, and GMM-7 and GMM-12 get a scope comment. A P4 that has not run because the stack has no Gold does not trigger the switch.
