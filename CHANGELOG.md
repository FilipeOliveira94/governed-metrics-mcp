# Changelog

What each milestone delivered, newest first. The plan is in [ROADMAP.md](ROADMAP.md).

## v0.1.0 Governed batch metrics for agents (2026-12-27)

The first version to run: an MCP server over stdio, on the synthetic BioGuardia data of the Open Data Platform. Batch data only.

- **An agent gets numbers from 21 metrics without writing SQL.** `list_metrics` shows what it can ask, `query_metric` gives the values by zone, species, sensor and other dimensions, and `explain_metric` shows the definition, the SQL and the Gold models behind a request. A request can ask for one value over a whole time range, also for averages, rates and distinct counts. On the platform's Trino, each metric equals hand-written SQL (GMM-7, GMM-11, GMM-12, GMM-13, GMM-33, GMM-37).
- **Every answer says how current and how complete it is.** It names the days it covers, its as-of day, the days with no loaded export and the platform build. A platform build that could name a day before its values had arrived stops the server from starting (GMM-11, GMM-31). When the build does not check that each zone code is one zone, requests by zone code are refused (GMM-30).
- **The server decides what can be asked.** It serves only listed metrics and dimensions, only from BioGuardia Gold, and refuses other names, unsafe filter values and too long date ranges before the metric's query runs. A query that passes the limit on time or, on Trino, data read is stopped, and a result with too many rows is refused, not cut. A refusal says how to narrow the question (GMM-8, GMM-9).
- **Tool calls leave a line in an audit log,** without filter values, results, SQL or secrets. Several servers can share the file (GMM-10, GMM-28).
- **Anyone can try it without the platform.** `make demo` answers one question from a small DuckDB sample, and an MCP client can use the same sample (GMM-14, GMM-18).
- **It is measured against text-to-SQL on 30 questions with reviewed answers.** The first recorded run is in the [README](https://github.com/FilipeOliveira94/governed-metrics-mcp#results), with what it does and does not show (GMM-15, GMM-16, GMM-17, GMM-43).

Not there yet: live state from Kafka, which is planned for v0.2. The evaluation harness can record less than a run cost after some failures (GMM-45); the recorded run had none of them.

## v0.0.0 One governed metric over MCP (2026-12-22)

A proof on synthetic data. There is no server to install or run yet.

- **An agent can ask for a metric without writing SQL.** An MCP client calls `query_metric` over stdio with a metric, a grain and two dates, and gets the values and the time of the latest data in that range. The tool offers one metric, patrol minutes by hour, on a small in-memory DuckDB sample (GMM-6).
- **The numbers come from the platform's own metric definitions.** MetricFlow writes the SQL from the Open Data Platform's semantic manifest. For five test queries, the results equal hand-computed values on DuckDB and hand-written SQL on Trino 484 as the read-only user (GMM-5, [proof](docs/proofs/v0.0.md), [ADR-0001](docs/decisions/0001-semantic-engine.md)).

Not there yet: the Trino connection in the server, row limits, timeouts, the audit log, and the report of gaps and stale data. All are in v0.1.0.
