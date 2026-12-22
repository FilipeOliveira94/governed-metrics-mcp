# Query policy

Epic issue: [GMM-2](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/2) · Slug: `query-policy`
Its issues are the epic issue's sub-issues on GitHub; this doc does not list them.

## Definition

The checks every request passes before any query reaches the warehouse.

## Decisions

- 2026-12-21: Two layers: the server validates names and limits before SQL generation and checks the generated SQL's relations before it runs; Trino's read-only user and catalog are the second layer, not the only one. (repository setup PR)
- 2026-12-22: Filters are a field, an operator (`in`, `not_in`) and values. The server quotes each value with sqlglot and refuses `{ } % #`, because MetricFlow renders a filter as a Jinja template even inside quotes. (GMM-8)
- 2026-12-22: `not_in` also counts rows whose value is unknown, for every field, so `in` and `not_in` add up to the total. A plain SQL `NOT IN` drops those rows without a word. Decided by Filipe. (GMM-8)
- 2026-12-22: A dimension or entity that looks like a person, a location or free text stops the server from loading the manifest, even when no served metric uses it. So does an allowlisted dimension that points at another column. Other new dimensions load and stay hidden. (GMM-8)
- 2026-12-22: Dates go from 2001-01-01 to 2040-12-30, the range MetricFlow handles without a failure or a silent change. (GMM-8)

## Reports

None yet.

## User feedback

None yet.

## Contributing factors

- ODP-141: Trino authenticates every client over HTTPS; `governed-metrics-mcp` reads `iceberg_readonly.bioguardia_*` only and may not set session properties.
- ODP's Gold boundary test keeps identifiers, free text and person locations out of Gold. PII protection in Silver (ODP-97) is still open.

## Limitations

- Trino has password authentication but runs on one machine; the policy is not a multi-tenant control.
- The names that mean a person, a location or free text are a copy of ODP's Gold boundary plus a few more (`PERSONAL_COLUMN` in `policy/allowlist.py`). A change in ODP does not reach the copy; the allowlist is the main guard.
- The values of zone type and taxon group are a copy of ODP's contracts. A new one can be grouped by at once, but filtered by only after the list changes here.

## Risks

- A path that skips the policy, or a limit the read-only user cannot set: `query-policy`.
- A dimension that identifies a person, or a value in the audit log: `personal-data`.
- The Trino password in a log, argv or error: `secrets`.
