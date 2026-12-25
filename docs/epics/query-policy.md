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
- 2026-12-22: The limits are constants in `policy/limits.py`: 31 days by hour, 366 by day, 1,830 by week or coarser; 5,000 rows; 30 s; 1 GB read on Trino. They are not settings, because the MCP client that launches the server could change those. Values approved by Filipe. (GMM-9)
- 2026-12-22: This server enforces the time and scan limits, not Trino. ODP lets the read-only user set no session property, and resource groups have no per-query limit. Trino could hold per-user defaults in a session property manager, but Filipe decided that a limit of this server belongs here. The server reads the query's elapsed time and bytes at each poll and cancels it. (GMM-9)
- 2026-12-22: A result over the row limit is refused, not cut, because a cut list reads as complete. The SQL asks for one row more than the limit to tell. (GMM-9)
- 2026-12-22: Every tool gets its rows from `run_request` in `server/warehouse.py`. A test fails when another module of the server names `run_sql`, a runner or a database client; GMM-11 adds `__main__.py` to its list. (GMM-9)
- 2026-12-22: Every `tools/call` that reaches the SDK's middleware leaves one audit line, also when its arguments are malformed or its tool is unknown ("Limitations" has the calls that do not get that far). The line holds the server's own copy of a name it knows. For any other name it says only which field had one: a client can type a person's name or a password there, and a hash of a short text can be guessed. (GMM-10)
- 2026-12-22: The audit log is a file, not stderr, because the MCP client decides what happens to stderr. The server does not start until `GOVERNED_METRICS_AUDIT_LOG` names it. Decided by Filipe. (GMM-10)
- 2026-12-22: When the line cannot be written, the client gets a fixed error instead of the answer, so no answer goes unlogged. A full disk stops the server from answering. Decided by Filipe. (GMM-10)
- 2026-12-22: Log records on stderr leave out their text, for every library: the SDK, MetricFlow and the database clients put dates, SQL and values in messages and exceptions. Level, logger, exception types and places in the code stay. (GMM-10)
- 2026-12-22: Refusal rules in the log come from a fixed list (`RULES` in `policy/audit.py`); any other is logged as `other`. Tools name their arguments `metric`, `dimensions` and `grain`, the names the log reads. (GMM-10)
- 2026-12-22: One answer runs up to 7 queries, one after the other: the loaded days, the metric, and one for each filter on a zone code, reserve or species. All of them go through `prepare.py` and `run_request`, with the row, time and scan limits on each. When one of the server's own checks passes a limit, the call is refused, because an answer without its as-of day breaks rule 5. (GMM-11)
- 2026-12-22: The check of which filter values exist has no time range, the one exception to rule 4: the zone and species tables have no date. It looks up at most 20 values. Without it, a misspelt zone would read the same as a zone with no patrols. Decided by Filipe. (GMM-11)
- 2026-12-22: Each write to the audit log holds a file lock (`flock`), so servers can share the file. It waits at most 1 s, then fails like any other write: a suspended server must not freeze the others. `flock` binds only servers that ask for it and may not reach other machines on a network drive. (GMM-28)
- 2026-12-23: The grain `whole_range` has the 1,830-day limit of the grains from week to year. When such an answer has too many rows, the refusal suggests fewer dimensions or a filter, not a shorter range, because each row is a group. Approved by Filipe. (GMM-33)

## Reports

- 2026-12-25 (GMM-37, `tests/integration/test_limits_trino.py` on Trino 484 with the ODP-187 history, scale 0.1): all 49 tests passed. The largest request read 18.8 MB (species richness and the two detection counts, by week and every dimension), against the limit of 1 GB. The slow query was stopped after 30.1 s, and the scan past a 1-byte limit after 1.0 s.
- 2026-12-23 (GMM-33, `tests/integration/test_limits_trino.py` on Trino 484 with the ODP-201 Gold): all 49 tests passed. One value over 1,830 days read at most 4.85 MB (species richness and the two detection counts), against the limit of 1 GB. This Gold is scale 0.1 and holds six days of exports, so a full history will read more.
- 2026-12-23 (GMM-11, `tests/integration/test_limits_trino.py` on Trino 484, now through `query_metric`'s path): all 9 tests passed on the ODP-175 Gold and on the ODP-201 Gold. The slow query was stopped after 30.1 and 30.2 s, and the scan past a 1-byte limit after 1.2 and 1.1 s.
- 2026-12-22 (GMM-9, `tests/integration/test_limits_trino.py` on Trino 484 with the ODP-175 Gold): all 9 tests passed. A slow query was cancelled 30.2 s after it started, and a scan past a 1-byte limit after 4.3 s; asked again, Trino answered `USER_CANCELED` for both. The widest allowed request over October 2026, with every dimension, read 0.16 MB for patrol minutes and 1.6 MB for naive occupancy, against the limit of 1 GB.

## User feedback

None yet.

## Contributing factors

- ODP-141: Trino authenticates every client over HTTPS; `governed-metrics-mcp` reads `iceberg_readonly.bioguardia_*` only and may not set session properties.
- ODP's Gold boundary test keeps identifiers, free text and person locations out of Gold. PII protection in Silver (ODP-97) is still open.

## Limitations

- Trino has password authentication but runs on one machine; the policy is not a multi-tenant control.
- The names that mean a person, a location or free text are a copy of ODP's Gold boundary plus a few more (`PERSONAL_COLUMN` in `policy/allowlist.py`). A change in ODP does not reach the copy; the allowlist is the main guard.
- The values of every field with a closed list in `FILTER_VALUES` (`policy/allowlist.py`), such as zone type, taxon group and incident type, are a copy of ODP's contracts. A new one can be grouped by at once, but filtered by only after the list changes here.
- The time and scan limits hold only for queries this server sends. Another program that logs in to Trino with the same password has none.
- On Trino the limits are checked at each poll, about once a second, so a query can read for about a second past the scan limit before it is cancelled. If Trino stops answering, the request fails after 10 s more, and the query may run on, without limits, until Trino drops it (5 minutes after the last poll by default).
- MetricFlow widens a range to whole periods: one day at year grain reads the whole year. The range limit counts the days asked for.
- There is no limit on how many queries run at the same time.
- The audit log is a local file that its owner can edit, and nothing rotates it (about 300 bytes a call).
- The audit log has no line for two kinds of message that the SDK stops before its middleware, so no tool runs. One is a message it cannot read as a JSON-RPC request; the client gets no response. The other is a `tools/call` whose protocol envelope (`_meta`) is missing, cut, of an unknown version, or of another protocol version than the connection; the client gets an error, and a test checks it.
- A server that is killed leaves no line for the calls in progress. When the client disconnects, a call can be logged as `answered` though the answer never arrived.

## Risks

- A path that skips the policy, or a limit the read-only user cannot set: `query-policy`.
- A dimension that identifies a person, or a value in the audit log: `personal-data`.
- The Trino password in a log, argv or error: `secrets`.
