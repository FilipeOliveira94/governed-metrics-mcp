# Metric tools

Epic issue: [GMM-1](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/1) · Slug: `metric-tools`
Its issues are the epic issue's sub-issues on GitHub; this doc does not list them.

## Definition

The MCP tools an agent calls to find, query and explain governed metrics.

## Decisions

- 2026-12-21: Metric definitions come from ODP's BioGuardia semantic layer (ODP-140); this repo defines none. BioGuardia only, no Olist data. Transport stdio, official MCP Python SDK 2.x. (repository setup PR)
- 2026-12-22: MetricFlow writes the metric SQL ([ADR-0001](../decisions/0001-semantic-engine.md), GMM-5, GMM-6).
- 2026-12-22: The v0.0 `query_metric` is a proof with no request policy, row limit, timeout, audit log or gap report. No warehouse connection ships before GMM-8, GMM-9, GMM-10 and GMM-11 add them. (GMM-6)
- 2026-12-22: The server loads one published build at startup and keeps it until a restart. The allowlist is code (`policy/allowlist.py`), not configuration: a metric or dimension that ODP adds stays hidden until a reviewed line names it, and a listed name that ODP drops stops the server. (GMM-7)
- 2026-12-22: Shared pieces for the v0.1 tools: every tool gets its SQL from `policy/prepare.py`, turns a request down with `policy/refusal.py`, and is registered through `server/registration.py`. The build id is `<stamp>__<run label>` from `run.json`. (GMM-7)
- 2026-12-22: `explain_metric` starts its lineage from the tables in the generated SQL, so a zone table joined for one request is in it. It names dbt models in `iceberg.bioguardia_*` only. Everything else those models read directly is one count, so the agent sees how much the Gold tables are built from; what is further upstream is not counted, because ODP's `gold_pending_changes` would add tables of other domains (Filipe). (GMM-12)
- 2026-12-22: `query_metric` takes its as-of day and gaps from ODP's `mart_bioguardia_export_days`, through ODP's own metric, never from the metric's rows. A day whose export failed can still hold hours that came with another day's export, and a loaded day can have no rows. Every BioGuardia mart behind a metric is built from the `bioguardia_ops` export, so the server checks that one; a test fails when an allowlisted metric reads another. (GMM-11)
- 2026-12-22: Data is stale when its newest loaded day is more than 2 days before today (-03:00), whatever the range asked for: a complete answer about October still says that loading stopped. The age is a constant, because the MCP client that starts the server could change a setting and hide old data. Decided by Filipe. (GMM-11)
- 2026-12-22: Missing days are looked for in the days the values really cover. MetricFlow widens a range to whole periods, and a weekly metric by month counts each week in the month of its Monday. (GMM-11)
- 2026-12-22: Column names come from the generated SQL: MetricFlow returns dimensions in its own order, not the request's. (GMM-11)
- 2026-12-23: The server starts only on a manifest where the loaded days are written after every other table of ODP's semantic layer. ODP does this since ODP-201; before it, a Gold build that was running, or had failed halfway, could name a day that the values did not have. Filipe held GMM-11 until ODP fixed it. (GMM-11, GMM-31)
- 2026-12-23: v0.1 serves 21 metrics and 11 dimensions, approved by Filipe. They cover every evaluation question that names a metric, except q22 (loaded days per source); q01 and q19 also need one value over a whole range (GMM-33). None needed a change in ODP. (GMM-13)
- 2026-12-23: A metric whose rows change after their period (alerts, incidents, notices, fines, survival, carbon) is as of the newest loaded day, and a failed export after the period counts as missing. For the two patrol metrics only the next day's export counts, which brings the evening hours of patrols that ended after midnight. `ARRIVAL` in `policy/allowlist.py` says which metrics these are. No new answer field: `as_of` and `missing_days` have one meaning for every metric (Filipe). This narrows the GMM-11 rule that looks only at the days the values cover. (GMM-13)
- 2026-12-23: The carbon surveys of a month come with the first export of the next month, so that day counts as missing until it is loaded. (GMM-13)
- 2026-12-23: Patrol metrics are served at every grain. The hour-only rule was the adapter's guard against a MetricFlow bug, and made a weekly patrol answer by zone too long for the row limit. (GMM-13)
- 2026-12-23: A zone is identified by its code. ODP-200 made it unique, and `zone_id` stays out of the allowlist. The reference SQL groups by `zone_id`, so two zones under one code fail the tests. (GMM-13)
- 2026-12-23: Nothing is grouped or filtered by zone code, in `query_metric` or `explain_metric`, when the loaded `manifest.json` lacks ODP's uniqueness test on `dim_bioguardia_zones.zone_code` (`unique_dim_bioguardia_zones_zone_code`, ODP-200), or has one that only warns or skips rows. The rest is served, and the refusal says why. Decided by Filipe. (GMM-30)
- 2026-12-23: Every metric has a hand-written statement in `tests/fixtures/reference.py`, compared with the server's answer at each grain and by each dimension, on DuckDB in CI and on Trino by hand. A metric without one fails CI. (GMM-13)
- 2026-12-23: One value over a whole range is a grain, `whole_range`, that every metric has. An optional `grain` was rejected: a forgotten one would change the answer without a word. MetricFlow then widens the range to the metric's finest grain, and `covers` names those days; the as-of day and the missing days follow the same rules as at any grain. Approved by Filipe. (GMM-33)
- 2026-12-23: At `whole_range` without dimensions an empty range has one row, as MetricFlow returns it: null, or 0 for species richness, a distinct count. The server does not change the value. When days are missing, the notes say that a null or a 0 is unknown. Approved by Filipe. (GMM-33)
- 2026-12-23: The sample was exported once, from the ODP-187 history, and not first from the October Gold. Decided by Filipe. (GMM-14)
- 2026-12-23: The sample server is an entry point of its own (`governed_metrics_mcp.sample`), so no setting can turn the Trino server to sample data. It loads the published definitions and serves the 5 metrics whose tables are in `sample/`; the allowlist and the policy are the same code. The marts of alerts and incidents stay out: they have one row per alert or incident. 5 metrics and a limit of 2 MB approved by Filipe. (GMM-14)
- 2026-12-23: The demo compares the latest two whole weeks in which every day of the second, and the day after it, is loaded. A gap in the second week would show as a fall that did not happen; a gap in the first can only hide one. (GMM-14)
- 2026-12-23: None of the 10 zones where patrols fell most has survival data, so the demo says that, and compares survival in the 10 largest falls among the zones that have it. Approved by Filipe. (GMM-14)
- 2026-12-23: The export writes nothing unless the manifest and every table are from one build, no table changed while it read, and the sample server accepts the result. `manifest.json` is cut to the Gold models, their direct parents and the uniqueness tests, copied and never written by hand. (GMM-14)

## Reports

- [v0.0 proof](../proofs/v0.0.md): one governed metric over MCP, on DuckDB and Trino 484.
- 2026-12-25 (GMM-37, all of `tests/integration/` on Trino 484 with the ODP-187 history, build `20261224T223007Z__bioguardia-history-20261220`): 129 tests passed and none was skipped. Each of the 21 metrics equals its hand-written SQL at every grain, and by each dimension at one grain and at `whole_range`: 328 answers, 69,018 rows, 0.1 to 0.6 s an answer on average per metric. The carbon rule is now proven on Trino: 54 zones have two measured months, and a plain sum gives another number. In a copy with the periods moved to years without data, and without the 10 sample tests, whose days come from the sample, 111 tests failed with "no values in the period"; the 8 that passed read no metric values.
- 2026-12-24 (GMM-14, `tests/integration/test_sample_trino.py` on Trino 484 with the ODP-187 history, build `20261224T223007Z__bioguardia-history-20261220`): all 10 tests passed. The rows of the 5 sample tables equal those of Gold for the sample's days, and the 5 metrics on the sample equal hand-written SQL on Trino.
- 2026-12-24 (GMM-14, the carbon rule for a zone with two measured months, on the same Gold): the 5 tests that GMM-33 skipped passed, run from a copy with its dates changed.
- 2026-12-23 (GMM-33, all of `tests/integration/` on Trino 484 with the ODP-201 Gold, as for GMM-13): 113 tests passed and 5 were skipped. Each of the 21 metrics equals its hand-written SQL at every grain, `whole_range` included, and by each dimension at one grain and at `whole_range`: 328 answers, 37,025 rows, 0.2 to 1.0 s an answer on average per metric. Questions q01 and q19 were asked on this Gold with zones given by code; survival over every planting month equals SQL that has no time range. The 5 skips are again the carbon rule for a zone with two measured months.
- 2026-12-23 (GMM-13, all of `tests/integration/` on Trino 484 with the ODP-201 Gold, build `20261223T145725Z__good`, scale 0.1, exports of 1 to 6 October 2026): 75 tests passed and 3 were skipped. In `test_metrics_trino.py` each of the 21 metrics equals its hand-written SQL at every grain, and by each dimension at one grain: 197 answers, 25,449 rows, 0.2 to 1.3 s an answer on average per metric. The 3 skips are the carbon rule for a zone with two measured months, which this Gold does not have; the DuckDB tests cover it. The 600 zones have 600 different codes.
- 2026-12-23 (GMM-11, `tests/integration/test_query_metric_trino.py` on Trino 484 with the ODP-201 Gold, scale 0.1, 1 to 6 October 2026): all 4 tests passed. The failed export of 5 October was reported as missing, a reserve name with accents matched hand-written SQL, and the same name without them was reported as unknown. Each call took 0.5 to 1.4 s. The server accepts the manifest which that build published. An earlier version of these tests also passed on the ODP-175 Gold (scale 1 on part of its days), with calls of 0.2 to 2.1 s. `test_proof_trino.py` passed too, but for one test that skips when no zone has two measured carbon months.

## User feedback

None yet.

## Contributing factors

- ODP publishes `semantic_manifest.json` per Gold build (ODP-139) and grants the `governed-metrics-mcp` Trino user `SELECT` on `iceberg_readonly.bioguardia_*` (ODP-141).
- The manifest names catalog `iceberg`; this server queries `iceberg_readonly`.
- ODP's dbt lock pins MetricFlow; this repo follows it.

## Limitations

- The data is synthetic. Its history (ODP-187) has the exports of 2026-11-01 to 2026-12-20, with gaps.
- The Trino tests expect that history and fail on a Gold with other export days, with a message that names it. A Gold with the same days and another scale or seed is not told apart. Their dates are fixed, in `tests/fixtures/history.py` and in the tests, because dates read from the Gold would move with a fault. A new history needs new dates. (GMM-37)
- On a fixed history, such as an evaluation or the demo sample, answers say the data is stale once it is more than 2 days old.
- The sample starts on the Monday of the demo's first week. Loaded days before it are not in the sample, so its survival answers list them as missing, although their exports are in the values. (GMM-14)
- The sample is as old as its last export, and only a run of `tests/integration/test_sample_trino.py` against that Gold shows that it equals it. Hashes in `sample.json` stop a changed file, not a sample exported from wrong data. (GMM-14)
- `make export-sample` reads Gold outside the tools, as the read-only user. It has the server's time and scan limits, but no row limit. Four reads have no time range: the zone and species tables, which have no date (accepted by Filipe with the plan), the latest snapshot of each table, and the list of export days, from which it picks the weeks. (GMM-14)
- The loaded days say that an export arrived, not that each table in it was complete.
- The server knows that ODP's build checks zone codes for repeats, not that the zone table it queries passed. In Gold built at scale 1 before ODP-200, 765 codes stand for two zones each, and an answer by zone code would still merge them without saying so in two cases. One is a build that did not touch the zones: it publishes the whole project's manifest, test included, over the old table. The other is a build that failed on the test: it has already written the table and publishes no manifest, so a server that loaded an earlier one with the test keeps answering. `test_a_zone_code_is_one_zone_in_the_gold_behind_the_server` checks the table on Trino, by hand. Scale 0.1, which v0.1 uses, has no repeated code. (GMM-30)
- ODP merged the test before ODP-201, and the server does not start on a build older than ODP-201. So the refusal by zone code is for a manifest that lost the test or never had it, such as a hand-made sample or a build of an ODP branch. It lasts until the server restarts on a manifest with the test. (GMM-30)
- The as-of day of rule 5 is only as right as ODP's record of loaded days (ODP-201). Three cases can still name a day that the values do not have, until the next good build: a `dbt build --select` by hand that includes the record but not a mart that failed before; `make live-gold` by hand after a Silver run that failed halfway and a `silver-checks` run by hand that passed; and a full rebuild that removes days, while it runs or after it failed halfway. The scheduled incremental builds cause none of them. The read-only user cannot see any of them, so an answer does not say it.
- While a Gold build runs, or after one that failed, the values can already hold rows of a day that the answer calls missing. The answer says that they are incomplete.
- The server checks the build order in the manifest it loaded at start, not in the Gold it queries. It accepts a new manifest over a Gold that was built before ODP-201.
- A call has no time limit of its own. Each of its 2 to 7 queries has 30 s, so in the worst case an answer takes 210 s; on Trino the calls so far took 2.1 s or less.
- Days after the newest export count as missing, also when they are in the future.
- Trino access control holds only on the machine that runs the ODP stack.
- ODP has no read-only user for the manifest bucket, so `make fetch-manifest` reads it with the MinIO root credentials inside the `odp-minio` container (accepted by Filipe, 2026-12-22). A password with URL characters (`@`, `/`, `#`) makes it fail.

- An answer about alerts, incidents, notices, fines, survival or carbon can list days as missing that changed nothing for it. The server knows which exports are loaded, not what a failed one held.
- Such a metric's days before the first export count as missing. That is right: what happened then is not in the data. An answer on seedlings planted a year ago therefore always says that it can be incomplete.
- One value covers at most 1,830 days. Ratios, averages and distinct counts of two ranges cannot be combined, so there is no single value for more than about five years.
- One request has one range. Comparing two takes two requests.
- Notices, fines, survival and carbon have no grain finer than a month, and camera, species and detection metrics none finer than a week: ODP's marts are built that way.

## Risks

- MetricFlow SQL may differ between DuckDB and Trino 484 (the proof checks it). `published-numbers` when a metric answers wrong.
