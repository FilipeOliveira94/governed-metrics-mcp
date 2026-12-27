# Project status

Current state only; no history (that is in PRs, release notes and `docs/history/`). Updated by the PR that changes the state.

## Now

- **Open milestones:** none after [v0.1.0 Governed batch metrics for agents](https://github.com/FilipeOliveira94/governed-metrics-mcp/milestone/2), whose issues are all delivered ([CHANGELOG.md](CHANGELOG.md)). Live state (v0.2) has no milestone yet.
- **Live:** v0.1.0. The server runs from a checkout and serves `list_metrics`, `query_metric` and `explain_metric`, on 21 metrics ([README](README.md#run-the-server)). `make demo` answers one question without the platform, from a sample with 5 of them.
- **Evaluation:** the harness asks the 30 reviewed questions with the governed tools and with text-to-SQL, and scores the answers ([evals/README.md](evals/README.md)). The first full run is recorded, with its [report](evals/reports/2026-12-27-full.md) and [how to read it](docs/epics/evals.md#reports). `make release-check` compares later runs with it. The [README](README.md#results) shows its results, and a test compares them with the run.
- **Upstream:** ODP BioGuardia batch Gold is done (ODP v0.3.0): semantic layer (ODP-140), published manifests (ODP-139) and the read-only Trino user (ODP-141).

## Health

| Area | State | Note |
| --- | --- | --- |
| CI | set up | lint, format, secret scan, tests on DuckDB, the demo; no LLM, keys or ODP stack |
| Deploy | none | runs locally over stdio |

## Waiting on Filipe

- Keep `~/odp-data/bioguardia-history` (23 GB) at least until v0.1.0 is released, as decided on 2026-12-26: the expected answers hold only for that Gold build, so any later run or recheck needs it.

## Known limits

- Synthetic data; the evaluation set uses ODP-187's history: exports of 2026-11-01 to 2026-12-20, with five date gaps ([evals/README.md](evals/README.md)).
- Trino access control holds only on the machine that runs the ODP stack.
