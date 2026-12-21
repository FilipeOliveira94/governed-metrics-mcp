# Query policy

Epic issue: [GMM-2](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/2) · Slug: `query-policy`
Its issues are the epic issue's sub-issues on GitHub; this doc does not list them.

## Definition

The checks every request passes before any query reaches the warehouse.

## Decisions

- 2026-12-21: Two layers: the server validates names and limits before SQL generation and checks the generated SQL's relations before it runs; Trino's read-only user and catalog are the second layer, not the only one. (repository setup PR)

## Reports

None yet.

## User feedback

None yet.

## Contributing factors

- ODP-141: Trino authenticates every client over HTTPS; `governed-metrics-mcp` reads `iceberg_readonly.bioguardia_*` only and may not set session properties.
- ODP's Gold boundary test keeps identifiers, free text and person locations out of Gold. PII protection in Silver (ODP-97) is still open.

## Limitations

- Trino has password authentication but runs on one machine; the policy is not a multi-tenant control.

## Risks

- A path that skips the policy, or a limit the read-only user cannot set: `query-policy`.
- A dimension that identifies a person, or a value in the audit log: `personal-data`.
- The Trino password in a log, argv or error: `secrets`.
