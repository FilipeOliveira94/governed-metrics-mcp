# governed-metrics-mcp: project context

An MCP server that gives AI agents governed metrics and live state from a lakehouse, instead of free SQL. The case is BioGuardia, a fictitious environmental agency: about 24M rows a day and 1M telemetry events an hour, all synthetic, on the [Open Data Platform](https://github.com/FilipeOliveira94/open-data-platform).

## Problems it solves

| Problem | Solution | Evidence to publish |
| --- | --- | --- |
| Agents with free SQL invent joins and metrics | Agents choose from metrics defined in dbt; the server writes the SQL | Accuracy against text-to-SQL on the same questions |
| Agents can overload a warehouse or reach data they should not | Allowlist, query limits, read-only access, audit log | A test per rule and a set of refused requests |
| Agents answer from stale data | Live state from Kafka next to history, each with its age | Event-to-answer delay, and behavior when the consumer stops |
| Changes to prompts, models or metrics break answers silently | Evaluations as a release gate | A report per release |

**Demo questions**

- v0.1: "Where did patrol coverage fall this week, and is planting survival worse in the same zones?"
- v0.2: "Which zones have active fire alerts now, and is that above the usual for this week?"

## Scope

| Tool | Release | Returns |
| --- | --- | --- |
| `list_metrics` | v0.1 | Metrics, dimensions, grain and definitions |
| `query_metric` | v0.1 | Values by dimension, time range and filter, with the data's as-of time |
| `explain_metric` | v0.1 | Definition, generated SQL and lineage behind a number |
| `get_live_state` | v0.2 | Current alert state per zone, with its age |

**Out of scope:** writes, SQL tools, a chat UI, RAG, cloud hosting, support for other warehouses.

## Architecture

```text
MCP client -> server -> policy (allowlist, limits, audit) -> MetricFlow SQL -> Trino -> BioGuardia Gold
                                                         \-> live store <- consumer <- Kafka (v0.2)
```

- Metric definitions live in the Open Data Platform's dbt project. The server validates requests against `semantic_manifest.json`.
- A small DuckDB sample lets anyone run the demo without the platform.
- **Layout:** `src/governed_metrics_mcp/{server,policy,semantic,live}`, `sample/`, `evals/`, `tests/`, `docs/`.

## Rules

1. No tool accepts SQL. One exception, outside the server: the evaluation harness (`evals/harness/`) has a SQL tool for the text-to-SQL baseline. It is never part of the server, and every other rule holds for it.
2. Gold only; never Bronze, Silver or the `odp-evaluation` bucket.
3. Aggregates only: no row or location about a person, no free text.
4. Every query has a time range, row limit, timeout and, where the engine supports it, a scan limit. A refusal says how to narrow the question. One exception: the server's own check of which filter values exist has no time range, because the zone and species tables have no date; it looks up at most 20 values and keeps the other limits. The harness's SQL tool has no time range; it keeps the row limit, timeout and scan limit.
5. Every answer carries its as-of time. Missing or stale data is reported.
6. The audit log records time, tool, metric, dimensions, grain, duration, outcome (with the refusal's rule), manifest build id and which fields held a name off the allowlist; never that name, filter values, rows or secrets.
7. Published numbers come from a recorded run with model, date and question set.

## Releases

**v0.0 Proof.** MetricFlow SQL from ODP's published BioGuardia `semantic_manifest.json` runs on DuckDB and on Trino 484 as the read-only `governed-metrics-mcp` user, and an MCP client gets one metric over stdio. If MetricFlow does not fit, an ADR selects a YAML registry of SQL templates.

**v0.1 Governed metrics (batch).** Target: before 2027-01-04.
- Three tools and at least five metrics over the biodiversity, restoration and operations marts (ODP-103).
- 30 evaluation questions with reviewed answers, including ambiguous ones, date gaps, and ones that must be refused. Correct, wrong and refused are reported separately, against text-to-SQL.
- README with the problem, architecture, results, limits, a short recorded demo and the DuckDB sample.
- **BioGuardia only.** No Olist data in any release, sample or evaluation (decided 2026-12-21; BioGuardia batch Gold shipped in ODP v0.3.0).
- **Cut first:** number of metrics, then demo polish. **Never cut:** rules, tests, the evaluation.

**v0.2 Live state.** After the platform's streaming stage. `get_live_state` from Kafka alerts, handling duplicates, late events (up to 12 hours) and restarts; at-least-once. Alerts only, because raw readings are uncalibrated; `human presence` alerts are excluded.

## Checkpoints for v0.1

| Date | Done means |
| --- | --- |
| 2026-12-13 | v0.0 proof recorded; ODP-94 merged |
| 2026-12-20 | ODP-95 and ODP-103 merged, or the fallback applied; the 30 questions and answers committed |
| 2026-12-27 | Three tools and all policy tests pass; first evaluation run recorded |
| 2027-01-03 | v0.1 released with README, report and demo |

## Testing

- CI: unit, policy and tool-contract tests on DuckDB. No LLM or keys.
- Questions and expected answers are committed before the tools are tuned on them. A later change to one is listed in the report with its reason.
- Evaluations run on demand and commit their report. A release does not ship with a lower result on the same questions.

## Known limits

- The data is synthetic, and the author wrote the questions and answers. The report says so and shows every wrong answer.
- It runs on one machine and has no production users; nothing published claims otherwise.
- Trino authenticates every client over HTTPS (ODP-141), but the stack runs on one machine, so access control is not a multi-tenant control.
- The BioGuardia history (ODP-187) starts on 2026-11-01, ends on 2026-12-20 and has date gaps.

## Decisions

| Decision | State |
| --- | --- |
| MCP SDK | Official Python SDK 2.x, pinned (`mcp` 2.3.0 on 2026-12-08; `MCPServer`) |
| Semantic engine | MetricFlow at ODP's pinned version (0.213.0), Apache 2.0; confirmed or replaced by the v0.0 proof (ADR-0001) |
| Transport | stdio |
| Live store | Decided at v0.2 start; PostgreSQL preferred (already in ODP Compose) |
| Evaluation model | `claude-sonnet-5-6`, medium effort, both arms; its cost is measured with a dry run in GMM-16 |
| License | Apache 2.0 |

## Agent workflow

In `AGENTS.md`.

## References

- `docs/architecture/bioguardia-domain.md` in the Open Data Platform
