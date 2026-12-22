# Changelog

What each milestone delivered, newest first. The plan is in [ROADMAP.md](ROADMAP.md).

## v0.0.0 One governed metric over MCP (2026-12-22)

A proof on synthetic data. There is no server to install or run yet.

- **An agent can ask for a metric without writing SQL.** An MCP client calls `query_metric` over stdio with a metric, a grain and two dates, and gets the values and the time of the latest data in that range. The tool offers one metric, patrol minutes by hour, on a small in-memory DuckDB sample (GMM-6).
- **The numbers come from the platform's own metric definitions.** MetricFlow writes the SQL from the Open Data Platform's semantic manifest. For five test queries, the results equal hand-computed values on DuckDB and hand-written SQL on Trino 484 as the read-only user (GMM-5, [proof](docs/proofs/v0.0.md), [ADR-0001](docs/decisions/0001-semantic-engine.md)).

Not there yet: the Trino connection in the server, row limits, timeouts, the audit log, and the report of gaps and stale data. All are in v0.1.0.
