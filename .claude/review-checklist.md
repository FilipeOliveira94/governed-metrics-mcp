# Review checklist

`code-reviewer` reports on each item: MET, NOT MET, or not touched by this change. Items 1-7 are the rules in `AGENTS.md`; items 8 and 9 come from its "Data and access" section.

1. **No SQL in.** No tool argument, config value or prompt is passed to the warehouse as SQL or as a SQL fragment. Filters are built from allowlisted names and bound values. One exception, outside the server: the evaluation harness (`evals/harness/`) has a SQL tool for the text-to-SQL baseline. It is never part of the server, and every other rule holds for it.
2. **Gold only.** Every relation the server reads is in a `bioguardia_*` schema of `iceberg_readonly`. Generated SQL is checked for this before it runs. Lineage and errors name no Bronze, Silver or other Gold objects.
3. **Aggregates only.** No result, dimension or lineage entry exposes a person-level row, a location of a person or free text.
4. **Limits.** Each query path sets a time range, row limit and timeout, and a scan limit on Trino. The only query without a time range is `prepare_known_values`, with at most 20 values. The harness's SQL tool has no time range; it keeps the row limit, timeout and scan limit. A refusal names the limit and a narrower request. No path skips the policy.
5. **As-of.** Every answer carries its as-of time and reports missing or stale dates.
6. **Audit log.** It records only time, tool, metric, dimensions, grain, duration, outcome (with the refusal's rule), manifest build id and which fields held a name off the allowlist. Tests prove that such names, filter values, rows and secrets are absent, on stderr too.
7. **Published numbers.** Any number in the README, a report or a demo comes from a recorded evaluation run with model, date and question-set hash. A changed question or expected answer is listed with its reason.
8. **Secrets.** The Trino password, certificate and API keys are read from files or the environment at runtime; none is committed, logged, put in argv or echoed in an error.
9. **CI.** No CI job needs an LLM, a key or the ODP stack.
