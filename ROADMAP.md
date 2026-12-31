# Roadmap

Attributes only. Scope and acceptance live in each GitHub issue; order lives in milestones and issue dependencies (within a milestone: dependencies first, then issue number). Rules: `~/.agents/claude/frameworks/epics.md`.

## Epics

| Epic | Issue | Doc |
| --- | --- | --- |
| metric-tools | [GMM-1](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/1) | [docs/epics/metric-tools.md](docs/epics/metric-tools.md) |
| query-policy | [GMM-2](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/2) | [docs/epics/query-policy.md](docs/epics/query-policy.md) |
| live-state | [GMM-3](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/3) | [docs/epics/live-state.md](docs/epics/live-state.md) |
| evals | [GMM-4](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/4) | [docs/epics/evals.md](docs/epics/evals.md) |

## Later

Unscheduled work, no milestone, by type.

### Fixes

| ID | Title | Epic | Type | Milestone | Expected/Seen Risk | Expected/Seen Size | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| [GMM-45](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/45) | The harness can record less than a run cost | evals | fix | - | Med/- | Sm/- | Planned |

### Infrastructure

| ID | Title | Epic | Type | Milestone | Expected/Seen Risk | Expected/Seen Size | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| [GMM-48](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/48) | Add a verify skill and apply the 2026-12-31 lessons | evals | infrastructure | - | Hi/- | Sm/- | Planned |

## Delivered

One table per closed milestone, newest first.

### v0.1.0 Governed batch metrics for agents

Value: an agent answers BioGuardia questions from at least five governed metrics through three tools, inside the policy, and the accuracy against text-to-SQL is published from a recorded run.

| ID | Title | Epic | Type | Milestone | Expected/Seen Risk | Expected/Seen Size | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| [GMM-7](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/7) | Load the published semantic manifest and list_metrics | metric-tools | planned | v0.1.0 Governed batch metrics for agents | Med/Med | Md/Md | Delivered |
| [GMM-8](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/8) | Request validation: allowlist, Gold only, aggregates only | query-policy | security | v0.1.0 Governed batch metrics for agents | Hi/Hi | Md/Md | Delivered |
| [GMM-9](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/9) | Query limits and refusals that say how to narrow | query-policy | security | v0.1.0 Governed batch metrics for agents | Hi/Hi | Md/Md | Delivered |
| [GMM-10](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/10) | Audit log without values, rows or secrets | query-policy | security | v0.1.0 Governed batch metrics for agents | Hi/Hi | Sm/Md | Delivered |
| [GMM-11](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/11) | query_metric with as-of time and stale-data report | metric-tools | planned | v0.1.0 Governed batch metrics for agents | Hi/Hi | Md/Lg | Delivered |
| [GMM-12](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/12) | explain_metric: definition, SQL and Gold-only lineage | metric-tools | planned | v0.1.0 Governed batch metrics for agents | Med/Med | Sm/Md | Delivered |
| [GMM-13](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/13) | v0.1 metrics: at least five checked against reference SQL on Trino | metric-tools | planned | v0.1.0 Governed batch metrics for agents | Hi/Hi | Lg/Lg | Delivered |
| [GMM-14](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/14) | DuckDB sample and a demo without the platform | metric-tools | planned | v0.1.0 Governed batch metrics for agents | Hi/Hi | Md/Lg | Delivered |
| [GMM-15](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/15) | 30 evaluation questions with reviewed answers | evals | planned | v0.1.0 Governed batch metrics for agents | Hi/Hi | Md/Md | Delivered |
| [GMM-16](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/16) | Evaluation harness: governed tools against text-to-SQL | evals | planned | v0.1.0 Governed batch metrics for agents | Hi/Hi | Lg/Lg | Delivered |
| [GMM-17](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/17) | First recorded evaluation run and report | evals | planned | v0.1.0 Governed batch metrics for agents | Hi/Hi | Sm/Sm | Delivered |
| [GMM-18](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/18) | README: problem, architecture, results, limits, demo | evals | visibility | v0.1.0 Governed batch metrics for agents | Hi/Hi | Md/Md | Delivered |
| [GMM-28](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/28) | Servers sharing the audit log leave empty lines | query-policy | fix | v0.1.0 Governed batch metrics for agents | Med/Med | Sm/Sm | Delivered |
| [GMM-30](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/30) | A zone code can stand for two zones | metric-tools | fix | v0.1.0 Governed batch metrics for agents | Hi/Hi | Sm/Sm | Delivered |
| [GMM-31](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/31) | An answer can name a day its values do not have yet, while Gold builds | metric-tools | fix | v0.1.0 Governed batch metrics for agents | Hi/Hi | Sm/Sm | Delivered |
| [GMM-33](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/33) | One value over a whole time range | metric-tools | planned | v0.1.0 Governed batch metrics for agents | Hi/Hi | Sm/Sm | Delivered |
| [GMM-37](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/37) | Trino tests have fixed dates of an older Gold | metric-tools | fix | v0.1.0 Governed batch metrics for agents | Hi/Hi | Sm/Sm | Delivered |
| [GMM-43](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/43) | Evaluation questions ask for less than their expected answers | evals | fix | v0.1.0 Governed batch metrics for agents | Hi/Hi | Sm/Sm | Delivered |

### v0.0.0 One governed metric over MCP

Value: MetricFlow SQL for BioGuardia Gold runs on DuckDB and on Trino 484 as the read-only user, and an MCP client gets one metric over stdio.

| ID | Title | Epic | Type | Milestone | Expected/Seen Risk | Expected/Seen Size | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| [GMM-5](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/5) | Proof: MetricFlow SQL for BioGuardia Gold on DuckDB and Trino 484 | metric-tools | research | v0.0.0 One governed metric over MCP | Med/Med | Md/Md | Delivered |
| [GMM-6](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/6) | Proof: one metric over MCP stdio | metric-tools | planned | v0.0.0 One governed metric over MCP | Med/Med | Sm/Sm | Delivered |
