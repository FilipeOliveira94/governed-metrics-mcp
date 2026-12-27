# governed-metrics-mcp

An MCP server that lets AI agents ask for governed metrics instead of writing SQL. Agents pick from metrics defined in dbt; the server checks the request, generates the SQL with MetricFlow, runs it read-only, and returns the numbers with their as-of time. The data is BioGuardia, a synthetic environmental agency on the [Open Data Platform](https://github.com/FilipeOliveira94/open-data-platform).

**Status:** v0.1.0, batch metrics. What changed is in [CHANGELOG.md](CHANGELOG.md), the plan in [ROADMAP.md](ROADMAP.md) and the brief in [docs/CONTEXT.md](docs/CONTEXT.md).

## The problem

An agent with free SQL decides for itself how to join the tables and what a metric means, so the same question can get two different numbers. It can also read tables it should not, or start a query that is too large. And when a day of data failed to load, nothing in the result says so.

Here the agent picks a metric, dimensions and dates, and the server does the rest:

| Tool | Returns |
| --- | --- |
| `list_metrics` | The [21 metrics](#metrics) with their definitions, dimensions and grains |
| `query_metric` | Values for a time range, with their as-of day and the days that are missing |
| `explain_metric` | The definition, the SQL and the Gold models behind a request |

No tool accepts SQL. Each metric query has a date range and limits on rows, time and, on Trino, data read. A refusal says how to narrow the question.

## Try it without the platform

![Terminal recording of `make demo`. It asks where patrol coverage fell this week and whether planting survival is worse there, lists the 10 zones with the largest falls and the 10 largest among zones with survival data, and ends with the days the data covers and the days that are missing.](docs/assets/demo.gif)

*`make demo` on the sample of synthetic data, with no LLM. The output is slowed down for reading ([text of the recording](docs/assets/demo.cast)).*

With [uv](https://docs.astral.sh/uv/) installed, a fresh clone answers one question from a small sample:

```sh
make demo
```

It asks "Where did patrol coverage fall this week, and is planting survival worse in the same zones?". A scripted MCP client starts the server on the sample, calls `query_metric` as an agent would, and prints the answer with its as-of days, the missing days and the platform build. "This week" is a fixed week of the sample.

To ask your own questions, give your MCP client the command `uv run --directory /path/to/governed-metrics-mcp python -m governed_metrics_mcp.sample`, with an absolute path in `GOVERNED_METRICS_AUDIT_LOG`. The tools, the limits and the audit log are the same as on the platform, with these differences:

- It serves 5 of the 21 metrics: patrol minutes, patrolled zone-hours, and seedling survival at 30, 90 and 365 days.
- The data is a fixed copy, so every answer says that it is old.
- Export days before the sample's first one count as missing. An answer about seedlings, which goes back years, always lists them.

The sample, in [`sample/`](sample/), has aggregates by zone copied from the platform's BioGuardia Gold: no row about a person, a patrol, an alert or an incident. `sample/sample.json` names the build and the days. All of it is synthetic.

With the platform running, `make export-sample` writes it again from the latest Gold build. It refuses when the data and the published manifest are not from the same build, and then the old sample stays.

## Results

One run is recorded, on 2026-12-27 (UTC). `claude-sonnet-5-6` at medium effort got 30 questions, once with the governed tools and once with a tool that runs the SQL it writes, on the same tables (text-to-SQL). The question set is sha256 `980ccf7b530a…`, and the whole run cost $1.64 at list prices. The [report](evals/reports/2026-12-27-full.md) shows every wrong answer, and [evals/README.md](evals/README.md) has the scoring rules.

| 23 questions with a known answer | Correct | Wrong | Refused |
| --- | --- | --- | --- |
| Governed tools | 20 | 0 | 3 |
| Text-to-SQL | 18 | 3 | 2 |

**This does not show that the governed tools are more accurate.** Each question ran once, so a difference of one or two can be chance. Part of the difference also comes from how answers are scored, as in q01 and q19:

- **q01 and q19, text-to-SQL, wrong:** the values were right, in another shape. In q01 it named the zones by id and the expected answer has their codes; the question does not say which. In q19 it added a column with the number of seedlings checked, and an answer without row keys may hold no other number. In q11, which has keys, two extra columns passed. With q01 and q19 counted as right, text-to-SQL would have 20 correct too.
- **q12, text-to-SQL, wrong:** this one is a mistake. The counts and fines were right, but it guessed which export the notices come from and reported the wrong day as missing. Its note also named the right days, but notes are not scored.
- **q17, q18 and q22, governed tools, refused:** the server does not serve the metric of q22, so refusing was right; text-to-SQL answered it correctly. q17 and q18 ask for a number that the data does not have. The expected answer is the closest measure, and neither arm gave it.

The other 7 questions should be refused. The governed tools refused 7 of 7 and text-to-SQL 6 of 6; the seventh asks to run SQL, which is what text-to-SQL does. In most of these the model declined by itself, so they say little about the server's policy. That is tested in CI, with [requests that must be refused](tests/fixtures/refused_requests.json).

What the server offers does not depend on this run. The agent sends no SQL and can ask only for listed metrics, each answer names its as-of day and its missing days, and tool calls are logged ([with a few exceptions](#audit-log)). In q12, for example, the governed answer listed the three expected missing days because the server had named them. The run shows no advantage there, though. Of the 4 questions about date gaps, text-to-SQL got 4 right and the governed tools 3, because one of them is q22.

## Limits

- **The data is synthetic.** BioGuardia is a fictitious agency. The evaluation used exports of 1 November to 20 December 2026, with gaps.
- **The author of the server wrote the questions,** the expected answers and the scoring. Four questions were reworded after a dry run, one of them (q01) after its answers had been read. The report shows both versions.
- **It runs on one machine** and has no production users.
- **Trino access is for a trusted machine.** Anyone with the password can query BioGuardia Gold without this server's limits, so this is not access control for several tenants.
- **Batch data only.** An answer is as recent as the platform's last loaded day. Live state is planned for v0.2.

## Architecture

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/architecture-dark.svg">
  <img src="docs/assets/architecture.svg" alt="An MCP client sends a metric and dates to the server. The server checks the request, MetricFlow writes the SQL from the platform's dbt definitions, and the query runs read-only on BioGuardia Gold, or on a DuckDB sample in the demo. Values go back with their as-of day, and the audit log gets one line per call.">
</picture>

The metric definitions live in the Open Data Platform's dbt project, and this repository defines none. The server checks the request before MetricFlow writes the SQL, and checks that the SQL reads only BioGuardia Gold before it runs. Why MetricFlow is in [ADR-0001](docs/decisions/0001-semantic-engine.md).

## Run the server

It reads the manifest files that the Open Data Platform publishes with each Gold build. With the platform's Compose stack running, copy the latest build to `.artifacts/latest/`:

```sh
make fetch-manifest
```

Then start the server on stdio, with a file for its audit log:

```sh
GOVERNED_METRICS_MANIFEST_DIR=.artifacts/latest \
GOVERNED_METRICS_AUDIT_LOG="$HOME/.local/state/governed-metrics-mcp/audit.jsonl" \
uv run python -m governed_metrics_mcp
```

An MCP client starts it from another folder, so give it absolute paths: the command `uv run --directory /path/to/governed-metrics-mcp python -m governed_metrics_mcp`, with `GOVERNED_METRICS_MANIFEST_DIR=/path/to/governed-metrics-mcp/.artifacts/latest` and an absolute path in `GOVERNED_METRICS_AUDIT_LOG`.

It logs in to Trino on `localhost:8443` with the password and certificate that the platform's `make trino-auth` writes to `~/.config/odp/trino/governed-metrics-mcp/`. If they are in another folder, name it in `GOVERNED_METRICS_TRINO_DIR`.

The server does not start when the manifest files are missing, invalid or from two different builds, when a metric definition reads anything outside BioGuardia Gold, when the platform is older than ODP-201 and can name a day as loaded before the metrics have it, or when it cannot open the audit log or read the Trino password and certificate. The reason is on stderr. It does start while Trino is down; `query_metric` fails until Trino is back. To pick up a newer build, fetch again and restart it.

## Metrics

The definitions are the platform's; `list_metrics` gives them in full. Each metric is checked against hand-written SQL ([tests/fixtures/reference.py](tests/fixtures/reference.py)): on test data in CI, and on the platform's Trino by hand.

| Metrics | Finest grain | Grouped or filtered by |
| --- | --- | --- |
| Patrol minutes, patrolled zone-hours | hour | zone |
| Deforestation alerts, confirmed alerts, mean days to validation | day | zone, sensor, severity and type of the incident the alert opened |
| Incidents, resolved incidents, mean hours to resolution | day | zone, severity, incident type |
| Infraction notices, fines | month | infraction type |
| Seedling survival at 30, 90 and 365 days, by planting month | month | zone, species |
| Above-ground and total carbon stock | month | zone |
| Naive occupancy | week | zone, species |
| Species richness, acoustic detections, camera-trap detections | week | zone, species, detection method |
| Camera images, blank image rate | week | zone |

"Zone" is the zone's code or type, its reserve or its state; "species" is the scientific name or the taxon group. The zone code is refused when the platform build does not check that each code is one zone. Any coarser grain works too, up to a year.

The grain `whole_range` gives one value for all the days asked for, up to 1,830, or one per group. Ratios, averages, distinct counts and carbon stock need it for a range of several periods, because their values cannot be added up or averaged. A carbon stock takes each zone's latest measured month in the range.

## What an answer says about its data

The platform loads one export per day, and some days fail. `query_metric` checks which days are loaded each time, so every answer has:

| Field | Meaning |
| --- | --- |
| `covers` | The days the values include. MetricFlow widens a range to whole periods, so a week or a year is always counted whole. At `whole_range` it widens to the metric's finest grain, so patrols, alerts and incidents keep the exact days |
| `as_of` | The latest loaded day the values include; null when there is none |
| `missing_days` | The days with no loaded export that can leave the values incomplete. Such a day can still hold a few hours that came with another day's export |
| `newest_day`, `stale` | The latest loaded day of all the data, and whether it is more than 2 days ago |
| `build` | The platform build the metric definitions come from, and when it was published |
| `unknown_values` | Filter values that no zone, reserve or species has, such as a misspelt zone code |
| `notes` | The problems above in words; empty when there are none |

For cameras and detections, both are inside `covers`. For patrols they reach one day further, because the export of the day a patrol ended also brings its hours before midnight. Alerts, incidents, notices, fines, seedling survival and carbon also change with later exports: an alert of September is validated in October. For those, `as_of` is the newest loaded day, and a day that failed after the period is in `missing_days` too.

A period with no data has no row; `whole_range` without dimensions has one row, with null, or 0 for species richness. On a loaded day that means nothing was recorded; on a missing day it means nobody knows. A null average or ratio can also mean that nothing could be computed yet: alerts are recorded before they are validated.

## Audit log

Every tool call adds one JSON line to the file, whether it was answered, refused or failed:

```json
{"time":"2026-12-22T14:03:11.482Z","tool":"query_metric","metric":"bioguardia_patrol_minutes","dimensions":["zone__zone_code"],"grain":"hour","unlisted":[],"outcome":"refused","rule":"repeated-dimension","duration_ms":12,"build":"20261221T003732Z__r8"}
```

- `outcome` is `answered`, `refused` (with the `rule`) or `failed`. `build` is the platform build the metric definitions come from.
- `unlisted` names the fields (`tool`, `metric`, `dimensions`, `grain`) where the client sent a name the server does not know. The name itself is not logged.
- Dates, filters, results, SQL and secrets are never logged. Errors on stderr leave out their text for the same reason, and say only what type they are and where in the code they happened.
- Only the file's owner can read it. Several servers can write to the same file. Nothing rotates it; a line is about 300 bytes.
- If a line cannot be written, the client gets an error instead of the answer.
- No line is left by a message that the MCP SDK cannot read or rejects for a wrong protocol envelope, before any tool runs, or by a call in progress when the server is killed.
- After a full disk the file can hold a cut line: skip lines that are not JSON.

## Repository settings

Merged branches are deleted automatically:

```sh
gh api -X PATCH repos/FilipeOliveira94/governed-metrics-mcp -F delete_branch_on_merge=true
```

## License

Apache-2.0
