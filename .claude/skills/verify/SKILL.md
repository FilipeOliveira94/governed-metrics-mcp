---
name: verify
description: "Finds the bugs in your own change before the review gates do: runs the matching checks, uses the change as an MCP client would, and tries to break it. Use before review, for any change to the server, policy, metrics, sample, harness, evaluation questions or published text. Not for other docs-only changes."
---

# Verify your own change

Assume the change is wrong and look for the answer, refusal or number that shows it. Green tests are the start: they check the cases you thought of.

## 1. Run the checks that match

`uv sync` first. Read each command's exit status, not the tail of its output. Run them one by one, so that one failure does not hide the rest.

| Change | Run |
| --- | --- |
| Anything | `uv run ruff check .`, `uv run ruff format --check .`, `uv run pytest` |
| Server, policy, semantic, sample | The row above, and `make demo` |
| Trino SQL, limits, metrics, freshness | Also the integration tests of that area in `tests/integration/`, on the stack |
| Questions or expected answers | With the stack: `uv run python evals/check_answers.py check` |
| Scoring or report | `uv run python evals/run.py score evals/runs/<id>` for each committed run. It rewrites `scores.json`: a difference you did not mean is a bug |
| Before a release | `make release-check` |

- **Stack:** the Open Data Platform Compose stack serves one checkout at a time. Ask before you start it or a second project would use it. Without it, report the live checks as not run. Integration tests run as `uv run pytest -m integration <file>`, after `make fetch-manifest`.
- **Money:** `make eval-dry-run` and `evals/run.py full` make paid calls. They are not verification.

## 2. Use it as a client would

Call `list_metrics`, `explain_metric` and `query_metric` through an MCP client over stdio, with this worktree's code, and read the whole answer: values, as-of time, missing dates, refusal text.

- **Without the stack:** `uv run python -m governed_metrics_mcp.sample` serves `sample/` (`scripts/demo.py` shows the client). `tests/fixtures/stdio_server.py` serves the DuckDB fixture (`tests/test_mcp_stdio.py`). The sample server needs `GOVERNED_METRICS_AUDIT_LOG`: point it at a scratch file and read the file afterwards.
- **With the stack:** `uv run python -m governed_metrics_mcp`, with `GOVERNED_METRICS_MANIFEST_DIR` and the audit log variable.
- A `governed-metrics` server already connected to your session may run another checkout's code. Check before you take its answer as evidence.

A throwaway script outside the repo is the cheap way to try many requests.

## 3. Try to break it

Take each class the change touches and try the cases its tests do not have. Write the result you expect before you look.

- **Around the policy:** SQL in any argument, a name off the allowlist, a non-Gold relation, a dimension about a person, a request without a time range or past the limits, on every query path. A check that allows a name because the same SQL defines it has a test that uses the name outside that scope and expects a refusal.
- **Refusals:** a refusal that suggests a change has a test that applies it, exactly as worded, and checks that the policy accepts it.
- **Audit log and errors:** plant a name off the allowlist, a filter value and a secret-like string, then look for them in the log and on stderr.
- **Numbers and dates:** before you accept a comparison on real data, check that a wrong implementation would give another result on that data (an average of rates against a pooled rate, one day more or less). Try missing and stale days, a period with no data, and a build in progress.
- **Tool descriptions:** read each new sentence against every kind of metric: sum, ratio, average, distinct count, stock.
- **Evaluation data:** before you trust computed answers, check that the dataset's activity (reserves, states) is spread as the generator intends.
- **Questions:** the question or the prompt asks for every table its expected answer has. Then compare the text with the answer column by column.
- **Scoring rules:** the labels a right answer may carry are listed next to the wrong answers that must fail, and both are tested.
- **Published text:** a test that compares text with a run fails on two swapped values, an extra digit and a number it does not know, not only on a changed one. Check each sentence that explains a model answer against the whole submission, its note included.

## 4. Report

Put a table in the PR's Checks: what you tried, what you expected, what happened, on which commit. Add each command with its exit status, and what you did not run and why. "All passed" without the list of what was tried is not evidence. Never paste filter values, rows or secrets.

When a case fails, check the expectation first. A bug in your change gets a test that fails, then the fix, then a retry of what the fix touches. A bug that was already there becomes its own issue.
