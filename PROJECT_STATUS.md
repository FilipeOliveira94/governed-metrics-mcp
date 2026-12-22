# Project status

Current state only; no history (that is in PRs, release notes and `docs/history/`). Updated by the PR that changes the state.

## Now

- **Open milestones:** [v0.0.0 One governed metric over MCP](https://github.com/FilipeOliveira94/governed-metrics-mcp/milestone/1) (current), [v0.1.0 Governed batch metrics for agents](https://github.com/FilipeOliveira94/governed-metrics-mcp/milestone/2).
- **Live:** nothing; no release yet.
- **In progress:** none after the repository setup.
- **Upstream:** ODP BioGuardia batch Gold is done (ODP v0.3.0): semantic layer (ODP-140), published manifests (ODP-139) and the read-only Trino user (ODP-141).

## Health

| Area | State | Note |
| --- | --- | --- |
| CI | set up | lint, format, secret scan, tests on DuckDB; no LLM, keys or ODP stack |
| Deploy | none | runs locally over stdio |

## Waiting on Filipe

- Keep the ODP-175 checkout's Docker volumes until the first recorded evaluation run (GMM-17): the expected answers hold only for that Gold build.

## Known limits

- Synthetic data; BioGuardia history starts on 2026-11-26 and has date gaps. The evaluation set uses an earlier test build of Gold (1 to 22 October 2026, [evals/README.md](evals/README.md)).
- Trino access control holds only on the machine that runs the ODP stack.
