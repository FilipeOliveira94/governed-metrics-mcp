# governed-metrics-mcp

An MCP server that lets AI agents ask for governed metrics instead of writing SQL. Agents pick from metrics defined in dbt; the server checks the request, generates the SQL with MetricFlow, runs it read-only, and returns the numbers with their as-of time. The data is BioGuardia, a synthetic environmental agency on the [Open Data Platform](https://github.com/FilipeOliveira94/open-data-platform).

**Status:** v0.0, a proof. An MCP client gets one metric over stdio from synthetic test data, in the [test suite](tests/test_mcp_stdio.py) only; there is no server to install or run yet. The [proof report](docs/proofs/v0.0.md) has the results, the plan is in [ROADMAP.md](ROADMAP.md) and the brief in [docs/CONTEXT.md](docs/CONTEXT.md).

## Repository settings

Merged branches are deleted automatically:

```sh
gh api -X PATCH repos/FilipeOliveira94/governed-metrics-mcp -F delete_branch_on_merge=true
```

## License

Apache-2.0
