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

`reading` says how the question is understood, for people; only the rows, `match`, `missing` and `rule` can be scored. `keys` name a row and `values` carry a unit; a `fraction` runs from 0 to 1. A question that is not `date_gap` can also list `missing` dates (q01).

## Rules for a run

- The model is told that today is `reference_date`. Gold holds four later days, which no question asks about.
- `metrics` lists what the question needs. When one is outside the server's allowlist (GMM-13), the expected outcome for the governed tools is a refusal; the numbers still hold for the text-to-SQL baseline. The file does not change when the allowlist does.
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
- The Gold is a platform test build: 1 to 22 October 2026, with activity in one reserve until 21 October. No question compares reserves or states, because there is nothing to compare.
- The answers hold for one build. If its volumes are deleted or Gold is rebuilt, `check` fails and the answers need a new review.
