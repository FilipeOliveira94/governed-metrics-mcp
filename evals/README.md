# Evaluation questions

30 questions on BioGuardia Gold, each with the answer an agent should give. GMM-16 runs them and scores them; this folder only says what is right.

| File | Holds |
| --- | --- |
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
- Refusal questions test the server's policy. How the baseline is scored on them is decided in GMM-16.
- Once a run is recorded, a changed question or answer is listed in the next report with its reason.

## Checking the answers

With the ODP stack up on the build that `questions.yaml` names:

```bash
uv run python evals/check_answers.py check
```

It fails when a table has another Iceberg snapshot than the recorded one, or when a result differs: counts and money exactly, other numbers to 1e-9 relative. `print` shows the SQL results and `review` writes the review sheet.

## Limits

- The data is synthetic and the author wrote the questions and answers.
- The Gold is the platform's sealed history (ODP-187): exports of 1 November to 20 December 2026, one seed and one scale, with five planted gaps.
- Some comparisons have little to find: blank-image rates differ by less than one point between states (q15), and survival at 365 days by about three (q05).
- The answers hold for one build. If its data folder is deleted or Gold is rebuilt, `check` fails and the answers need a new review.
