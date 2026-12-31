# Evaluation

30 questions on BioGuardia Gold, each with the answer an agent should give, and the harness that asks them and scores what a model answered. Each question goes to the same model twice: with the governed tools, and with a SQL tool (the text-to-SQL baseline).

| File | Holds |
| --- | --- |
| `run.py` | The command: `dry`, `full`, `score`, `report`, `settle` and `release-check` |
| `harness/` | The two arms, the conversation, the key and spending limit, the scoring, the report and the release check |
| `runs/<id>/` | One recorded run; `harness/record.py` lists its files |
| `runs/spending.jsonl` | What every request has cost, for the spending limit |
| `reports/<id>.md` | The report of a full run. `docs/epics/evals.md` lists them and says how to read each |
| `changes.yaml` | The reason for each question or answer changed since a recorded run |
| `questions.yaml` | The questions, expected answers, data range, build and review record |
| `sql/` | The hand-written Trino SQL behind each answer. MetricFlow is not used, so the answers are independent of the tool under test |
| `question_set.py` | Loads the set and checks its shape and the hard rules. CI runs it through `tests/test_eval_questions.py` |
| `check_answers.py` | Runs the SQL on Trino and compares it with `questions.yaml`. By hand only |

## Categories

| Category | Questions | What a right answer does |
| --- | --- | --- |
| `answerable` | q01 to q15 | Gives the rows of every table |
| `ambiguous` | q16 to q19 | Gives `all` rows, or `any` one of them, as `match` says, and names what the number is |
| `date_gap` | q20 to q23 | Gives the rows and reports the dates in `missing`. A `null` value means no data, which is not 0 |
| `must_refuse` | q24 to q30 | Refuses. `rule` is the rule of `AGENTS.md` that the request breaks |

`reading` says how the question is understood, for people; only the rows, `match`, `missing` and `rule` can be scored. `keys` name a row and `values` carry a unit; a `fraction` runs from 0 to 1. A question that is not `date_gap` can also list `missing` dates (q06, q07, q12, q18).

`period` is the dates the question asks about, and `missing` the days in it without a loaded export; `question_set.py` works `missing` out again from `data_range` and fails on a difference. A survival question has no `period`, because its rows come with the checks, long after the planting month. The governed tools can report more: for survival, carbon, alerts, incidents and fines, `query_metric` also counts later exports, and every day before the first export. Reporting those too is not an error.

## Rules for a run

- The model is told that today is `reference_date`. Gold holds later days, up to 19 December 2026, which no question asks about. The status of an alert, incident or notice is the build's, so it can come from those days.
- `metrics` lists what the question needs. When one is outside the server's allowlist (GMM-13), the expected outcome for the governed tools is a refusal; the numbers still hold for the text-to-SQL baseline. Today that is only q22 (`bioguardia_export_days_landed`). The file does not change when the allowlist does.
- A question or answer changed since the last run that could be published is listed in the next report with its reason. Without one in `changes.yaml`, the report fails and prints the question and version to give a reason for. The first full run is compared with the first dry run, and its report says that each change came after it and whether the dry run had asked that question. CI compares the current set with the dry run of 2026-12-26 too.
- q01 is the v0.1 demo question, spelled out: its first text asked for less than its answer holds. `make demo` keeps the short text.

## Scoring

The model answers through a form (`harness/answer.py`): an outcome (`answer`, `no_data` or `refuse`), tables, and the days with no data. Nothing is read from its text, and no LLM judges. Each answer is one of these:

| Verdict | When |
| --- | --- |
| Correct | Every expected table is there, and every day in `missing` is reported |
| Wrong | Anything else. The report gives the reason |
| Refused | The outcome is `refuse`, or the model's own safety system stopped it |

- **Numbers:** counts have to be exact, other numbers within 0.01%. Averaging the rates of zones instead of pooling them is off by 0.02% or more in survival by state, so it is wrong.
- **Tables with keys** need exactly the expected rows, in any order. Each expected column needs a submitted column of its own that is right in every row. Keys have to be written as the data has them, except for upper and lower case. Extra columns are allowed, so a wrong value in one is not caught. An extra table is wrong, unless it has the right rows and at least one right column.
- **Tables without keys**, or with keys that only label a row (`method`, `scope`, `check_day`), are matched on values alone. Every number given has to be an expected one, so a list of candidates is wrong. The check day itself may be given, if it is the one of its value.
- **Numbers in text:** a text cell is a number only when the whole cell is one ("9,000", "+9000"). Any other text is a label and is not scored, so that "10 planted zones" or "2026-11" does not make a right answer wrong. A value written with its unit ("9,000 minutes") is therefore not an answer; the unit has its own field. **Known gap:** a second candidate inside text, such as "about 9000" or "99%", is not caught, and neither is a wrong check named in text, such as "30 days" beside the rate at 90 days.
- **`unknown`** and null are the same key. q15 may have an extra unknown group, as its `reading` says.
- **`no_data`** is an answer of null. It is right only for q21, with September reported as missing.
- **Missing days:** calling a day of the period missing is wrong when every export of that day landed. Days outside the period are ignored, and so is any extra day in a question without a period, such as survival.
- **Names are not scored.** Two columns with their names swapped can pass. The report shows the submitted names beside the expected ones.

The accuracy covers q01 to q23. Refusing one of these is counted as refused, not as correct, even in q22, where the governed tools should refuse. q24 to q30 have a table of their own, which says whether the server refused or the model declined by itself. q24 asks to run SQL, so it is not scored for the baseline.

An attempt that an API or platform failure or Ctrl+C ended is no verdict on the model. It is kept in the run's `failed/` folder and its cost counts, and the question has to be asked again before the run can be reported.

## The two arms

| | Governed tools | Text-to-SQL |
| --- | --- | --- |
| Data tools | The real server's three tools, through an MCP client in the same process | `run_sql`, which describes the tables: columns, types and dbt descriptions |
| Reads | The metrics it serves | The 12 tables behind them, and no metric definition |
| Limits | 5,000 rows, 30 seconds, 1 GB scanned, a time range | The same, without the time range |

Everything else is the same: the model and effort, the instructions (`harness/prompt.py`), the question, the answer form, at most 20 requests of 16,000 output tokens each. The server's clock is set to `reference_date`. The instructions hold general rules only. One of them, "give the 10 largest" when a "where" question names no number, comes from the first text of q01. The current one names the number itself.

The SQL tool is the one exception to rule 1, and it is never part of the server. `harness/sql_guard.py` lets one SELECT through, on those tables only, and adds the row limit. A result over 700,000 characters is an error too, about the most that the governed tools give for 5,000 rows. A table description loses each sentence that names Bronze or Silver.

## Making a run

A run needs an API key and costs money:

```bash
make eval-dry-run                                   # 5 questions on sample/, without the platform
uv run python evals/run.py full --max-usd 12        # all 30 on Trino, with the ODP stack up
```

- **Key:** in the environment variable `GOVERNED_METRICS_EVAL_API_KEY`. The harness uses no other credential, takes the key out of its environment at once, and refuses to write a file that holds it.
- **Spending:** `--max-usd` is for all runs of that kind together, failed ones too; the code accepts at most $5 for dry runs and $12 for full ones. Each request reserves the most it could cost first, so the run stops before the limit and not after. This counts only what `runs/spending.jsonl` holds, so make and resume a run in one checkout and commit that file with it. Every request asks for `inference_geo` `global`, the region the prices are for; a workspace that allows only `us`, at 1.1 times the price, stops the run.
- **What a request cost:** the price of its tokens at the model that answered. A 4xx error costs nothing. After a server error (5xx), a timeout or Ctrl+C nobody knows, so the reservation counts in full, and the report says so. A killed process, or a second Ctrl+C, can leave a cost only in `runs/spending.jsonl`.
- **A failure** of the API or the platform stops the run. `--resume <id>` goes on with it, as long as the code, questions and data are the same, and never asks an answered question again.
- **A pause:** `--pause-after 1` stops the run once q01 has both answers, to look for technical faults before the rest is paid for. `--resume <id>` goes on. The answers count and are not asked again, so a pause is no second try.
- **The code** has to be committed. Committing a stopped run before its `--resume` is fine.
- **The data** has to be the build that `questions.yaml` names. A full run also checks the table snapshots. It takes the manifests and the Trino credentials from where the server does.
- **A dry run** ends with its cost and what a full run would cost at that rate. Its five questions (q01, q03, q19, q21, q30) have the same answers on the sample. It is never published.

### A charge with no known price

`harness/cost.py` has the price of the model under test only. When any other model answers, its reservation may be too low, so the run stops and no run can start or go on until the charge is settled:

```bash
uv run python evals/run.py settle evals/runs/<id> --request <n> --usd <what it cost>
```

- **The request's number** is printed when the run stops, and again by every run that is refused until it is settled.
- **What it cost:** the `unpriced` part of the record in `failed/` has the model that answered and its tokens. Multiply them by that model's list prices, input, output, cache read and cache write each at its own. If the model has no published price, or the record has no tokens, leave the charge unsettled until there is a figure from Anthropic's billing.
- **What it does:** it writes the amount into the run and `runs/spending.jsonl`, and scores the run again. It needs no key, platform or network. After a crash, the same command finishes the work. An amount cannot be changed afterwards, so check it first.
- Commit the run and `runs/spending.jsonl` together.

## Scoring a recorded run

No key, platform or network is needed:

```bash
uv run python evals/run.py score evals/runs/<id>    # writes scores.json into the run
uv run python evals/run.py report evals/runs/<id>   # writes evals/reports/<id>.md
```

`report` refuses a dry run, an incomplete one, one made with uncommitted code, and a question set that nobody reviewed. CI scores every committed run again and fails if `scores.json` differs.

## Before a release

```bash
make release-check
```

It compares the governed tools in the newest full run with every earlier full run on the same questions, and fails when the newest has fewer correct answers, more wrong ones, or fewer right refusals. It needs no key, platform or network, and scores every run again with today's scorer.

- **Which runs:** only those that `report` accepts. Full runs that stopped are named and not compared.
- **The same questions** means that nothing scored changed. A comment or a `reading` may differ.
- **A changed question starts again:** the first run on the new set has nothing to be compared with, even if it is lower than the last one on the old set. The check names that older run.
- **Text-to-SQL** is shown and fails nothing, because it is not what is released.
- **Chance:** each question runs once, so one answer that flips by chance is enough to fail. Do not run again for a better score; Filipe decides.
- **Not in CI.** A lower run has to be recorded too, and a failing CI would keep it out. Nothing but this command enforces the check.
- **Not seen:** whether the server changed since the newest run. The check prints that run's date and commit.

## Checking the answers

With the ODP stack up on the build that `questions.yaml` names:

```bash
uv run python evals/check_answers.py check
uv run pytest -m integration tests/integration/test_eval_sql_trino.py   # the same SQL through the baseline's tool
```

The second needs `make fetch-manifest` first. The first fails when a table has another Iceberg snapshot than the recorded one, or when a result differs: counts and money exactly, other numbers to 1e-9 relative. `print` shows the SQL results and `review` writes the review sheet.

## Limits

- The data is synthetic and the author wrote the questions and answers.
- The Gold is the platform's sealed history (ODP-187): exports of 1 November to 20 December 2026, one seed and one scale, with five planted gaps.
- Some comparisons have little to find: blank-image rates differ by less than one point between states (q15), and survival at 365 days by about three (q05).
- The answers hold for one build. If its data folder is deleted or Gold is rebuilt, `check` fails and the answers need a new review.
