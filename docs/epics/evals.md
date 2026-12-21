# Evaluations

Epic issue: [GMM-4](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/4) · Slug: `evals`
Its issues are the epic issue's sub-issues on GitHub; this doc does not list them.

## Definition

The question set, recorded runs and reports that measure answer accuracy.

## Decisions

- 2026-12-21: The model under test is the MCP client's model, the same for both arms (governed tools and a text-to-SQL baseline). Scoring is deterministic: numbers within a stated tolerance, refusals as structured tool errors; no LLM judge. Default model `claude-sonnet-5-5` at medium effort, confirmed at GMM-16's plan with a measured dry run. (repository setup PR)

## Reports

None yet. Reports go to `evals/reports/`.

## User feedback

None yet.

## Contributing factors

- Expected answers depend on the Gold build; each question set records the build it was computed on.

## Limitations

- The data is synthetic and the author wrote the questions and answers. Reports say so and show every wrong answer.

## Risks

- Tuning tools on the questions after seeing them, or a number published without a recorded run: `published-numbers`.
- The API key in a log or a committed transcript: `secrets`.
