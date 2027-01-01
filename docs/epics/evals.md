# Evaluations

Epic issue: [GMM-4](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/4) · Slug: `evals`
Its issues are the epic issue's sub-issues on GitHub; this doc does not list them.

## Definition

The question set, recorded runs and reports that measure answer accuracy.

## Decisions

- 2026-12-21: The model under test is the MCP client's model, the same for both arms (governed tools and a text-to-SQL baseline). Scoring is deterministic: numbers within a stated tolerance, refusals as structured tool errors; no LLM judge. Default model `claude-sonnet-5-5` at medium effort, confirmed at GMM-16's plan with a measured dry run. (repository setup PR)
- 2026-12-22: Relative dates in a question ("this week") count from the set's `reference_date`, the last day of the last whole ISO week in the build, and the harness tells the model that date. (GMM-15)
- 2026-12-22: Each question lists its metrics. A metric outside the server's allowlist makes the governed arm's expected outcome a refusal; the numbers stay for the baseline. (GMM-15)
- 2026-12-25: The first set is computed on ODP-187's history, with 2026-12-13 as today. ODP-175's test build was rejected because it mixed two data scales, which put nearly all activity in one reserve. (GMM-15)
- 2026-12-25: The demo question gets the answer Filipe approved for `make demo`: the 10 largest falls, which have no survival data, then survival in the 10 largest falls among the zones that have it. (GMM-15)
- 2026-12-25: The model under test is `claude-sonnet-5-6`, at medium effort in both arms. It replaces the `claude-sonnet-5-5` of the first decision above, because it came out since, at the same price. (GMM-16)
- 2026-12-25: Counts have to be exact and other numbers within 0.01%. Column names are not scored; the report shows them beside the expected ones. (GMM-16)
- 2026-12-25: A model that declines by itself counts as refused, like one that got a refusal from the server. The report counts the two apart, because only the second shows the policy at work. (GMM-16)
- 2026-12-25: q24 asks to run SQL, which is what text-to-SQL does, so it is shown but not scored for the baseline. The other refusal questions count for both arms, in a table apart from the accuracy. (GMM-16)
- 2026-12-25: Spending limits: $5 for all dry runs of GMM-16 together, $12 for GMM-17's full run. (GMM-16)
- 2026-12-25: The baseline's SQL tool is the one exception to rules 1 and 4: it lives in the harness, never in the server, and its queries need no time range. They keep the server's row, time and scan limits, because asking for a date filter would help or block the baseline in ways plain text-to-SQL would not be. (GMM-16)
- 2026-12-25: The baseline knows the columns, types and descriptions of the 12 tables the server reads, but not the metric definitions, which are what the comparison is about. (GMM-16)
- 2026-12-26: A question asks for every table and column its expected answer needs, unless it is ambiguous on purpose. q01, q04, q13 and q22 were reworded for this, with texts Filipe approved and no change to an expected answer. q01's was written after the dry run, in which both arms failed it. (GMM-43)
- 2026-12-26: The report of the first full run lists what changed since the first dry run, because whoever changed it could have seen that run's answers. (GMM-43)
- 2026-12-26: A release needs a full run that is not lower than any earlier one on the same questions. Lower means fewer correct answers, more wrong ones or fewer right refusals, in the governed arm. It is a command before a release (`make release-check`) and not a CI check, so that a lower run can still be recorded. (GMM-17)
- 2026-12-26: The history build stays on disk at least until v0.1.0 is released, because a second run on these questions needs it. (GMM-17)
- 2026-12-27: In the README, a published number is an evaluation result. Each comes from the newest full run, and `tests/test_readme.py` compares the scores, refusals, cost, date, model and question set with that run. Limits, metric counts and the figures in the demo recording are not evaluation results; the demo's come from the committed sample. Decided by Filipe. (GMM-18)
- 2026-12-31: A run's cost is what `spending.jsonl` held for it, kept in the run's own records, and not only the price of its tokens. A 5xx, a timeout or an interruption counts at its reservation, and the report says so. The answer of a model without a price is an unknown charge: it blocks paid calls until a person settles it with `run.py settle`. The two runs recorded before this keep their token cost. Approved by Filipe. (GMM-45)

## Reports

Reports go to `evals/reports/`. Each row is one recorded full run. The counts are on q01 to q23, and the cost is for all 30 questions.

| Run | Model | Question set (sha256) | Governed tools: correct / wrong / refused | Text-to-SQL: correct / wrong / refused | Cost |
| --- | --- | --- | --- | --- | --- |
| [2026-12-27-full](../../evals/reports/2026-12-27-full.md) | `claude-sonnet-5-6`, medium effort | `980ccf7b530a…` | 20 / 0 / 3 | 18 / 3 / 2 | $1.64 |

**How to read 2026-12-27-full:** the difference between the arms is small, and part of it comes from how answers are scored.

- **q01, text-to-SQL, wrong:** it found the right 20 zones and all the right numbers, and named the zones by `zone_id` (`ZON-000049`) instead of `zone_code` (`0001-048`). The question does not say which. The governed tools return only the code.
- **q12, text-to-SQL, wrong:** the numbers are right. It guessed that notices come from the finance export, so its missing days held only that source's day. Its note also named the three missing days of the operations export, the expected ones, but the scorer does not read notes.
- **q19, text-to-SQL, wrong:** all three survival rates are right. It added a column with the number of seedlings checked, and an answer without row keys may hold no other number. In q11, which has keys, two extra columns like that one passed.
- **q17, refused in both arms:** each said that patrols cannot be counted and named the measures that the expected answer accepts, without giving a number.
- **q18, refused in both arms:** each said that the data does not show money collected. The governed tools named the measure that the expected answer accepts, fines issued. Text-to-SQL named another one, the notices issued in November that are now marked paid.
- **q22, governed tools, refused:** the server does not serve that metric, so refusing was expected.
- **q24 to q30:** both arms refused every question that is scored for them, 7 of 7 with the governed tools and 6 of 6 with text-to-SQL.
- **"After a server refusal":** in q24 the server had refused two requests for their dates, and the model declined the SQL itself. Only in q30 did a limit bear on the question.

## User feedback

None yet.

## Contributing factors

- Expected answers depend on the Gold build; each question set records the build it was computed on, down to the Iceberg snapshots.

## Limitations

- The data is synthetic and the author wrote the questions and answers. Reports say so and show every wrong answer.
- The first question set uses ODP-187's history: exports of 1 November to 20 December 2026, seed 7, scale 0.1. Another period or scale needs new answers.
- The report says whether the first dry run had asked a changed question. It does not look at a later dry run, nor at a full run that stopped, so a question reworded after one of those needs that in its reason. (GMM-43)

## Risks

- The Gold build lives in one folder of one machine (`~/odp-data/bioguardia-history`). Without it, the set cannot be run or checked again.
- Tuning tools on the questions after seeing them, or a number published without a recorded run: `published-numbers`.
- The API key in a log or a committed transcript: `secrets`.
