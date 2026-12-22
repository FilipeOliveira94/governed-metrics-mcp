# Project status

Current state only; no history (that is in PRs, release notes and `docs/history/`). Updated by the PR that changes the state.

## Now

- **Open milestones:** [v0.1.0 Governed batch metrics for agents](https://github.com/FilipeOliveira94/governed-metrics-mcp/milestone/2) (current).
- **Live:** the server runs from a checkout and serves `list_metrics` and `explain_metric` ([README](README.md#run-the-server)). `query_metric` runs in the tests ([docs/proofs/v0.0.md](docs/proofs/v0.0.md)).
- **In progress:** GMM-15 (draft PR #21, on hold).
- **Upstream:** ODP BioGuardia batch Gold is done (ODP v0.3.0): semantic layer (ODP-140), published manifests (ODP-139) and the read-only Trino user (ODP-141).

## Health

| Area | State | Note |
| --- | --- | --- |
| CI | set up | lint, format, secret scan, tests on DuckDB; no LLM, keys or ODP stack |
| Deploy | none | runs locally over stdio |

## Waiting on Filipe

- Nothing open.

## Known limits

- Synthetic data; BioGuardia history starts on 2026-11-26 and has date gaps.
- Trino access control holds only on the machine that runs the ODP stack.
