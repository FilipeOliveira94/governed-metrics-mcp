"""GMM-18: the README's evaluation numbers are those of the newest full run.

The run is scored again here from its transcripts, so neither the report nor `scores.json` can hide
a wrong number. The results section may hold no digits that are not checked; numbers in words are
read by hand. A PR that changes only the README skips CI's tests; the run on `main` has them.
"""

from __future__ import annotations

import pathlib
import re

import pytest
from harness.record import Arm
from harness.release import tally
from harness.results import publishing_problems, recorded_runs, score_sheet, scores
from harness.score import Verdict

ROOT = pathlib.Path(__file__).parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
RUN = [r for r in recorded_runs(ROOT / "evals" / "runs") if not publishing_problems(r)][-1]
ANSWERS = [q for q in RUN.questions if q["expected"] == "answer"]
QUESTION_ID = re.compile(r"\bq\d+\b")
# The two sets below explain answers of one run. A new full run needs the README's results section
# written again, and these with it.
# Right values in another shape: "with these counted as right" adds them to the correct ones.
OTHER_SHAPE = {"q01", "q19"}
# Named to compare with q19, and neither wrong nor refused.
COMPARED = {"q11"}


def _with(arm: Arm, verdict: Verdict, questions: list = ANSWERS) -> set[str]:
    found = scores(RUN)
    return {q["id"] for q in questions if found[q["id"], arm].verdict is verdict}


def _phrases() -> list[str]:
    """What the results section has to say, each phrase with the words around its numbers."""
    info, governed, baseline = RUN.info, tally(RUN, Arm.GOVERNED), tally(RUN, Arm.BASELINE)
    date_gaps = [q for q in ANSWERS if q["category"] == "date_gap"]
    assert OTHER_SHAPE <= _with(Arm.BASELINE, Verdict.WRONG)
    assert baseline.correct + len(OTHER_SHAPE) == governed.correct
    return [
        f"One run is recorded, on {info.started_at:%Y-%m-%d} (UTC). `{info.model}` at"
        f" {info.effort} effort got {len(info.questions)} questions, once with",
        f"is sha256 `{info.question_set_sha256[:12]}…`, and the whole run cost"
        f" ${float(score_sheet(RUN)['cost_usd']):.2f} at list prices.",
        f"(evals/reports/{info.id}.md)",
        f"\n| {len(ANSWERS)} questions with a known answer | Correct | Wrong | Refused |\n",
        f"\n| Governed tools | {governed.correct} | {governed.wrong} | {governed.refused} |\n",
        f"\n| Text-to-SQL | {baseline.correct} | {baseline.wrong} | {baseline.refused} |\n",
        "With q01 and q19 counted as right, text-to-SQL would have"
        f" {baseline.correct + len(OTHER_SHAPE)} correct too.",
        f"The other {len(info.questions) - len(ANSWERS)} questions should be refused. The governed"
        f" tools refused {governed.right_refusals} of {governed.to_refuse} and text-to-SQL"
        f" {baseline.right_refusals} of {baseline.to_refuse}; the seventh",
        f"Of the {len(date_gaps)} questions about date gaps, text-to-SQL got"
        f" {len(_with(Arm.BASELINE, Verdict.CORRECT, date_gaps))} right and the governed tools"
        f" {len(_with(Arm.GOVERNED, Verdict.CORRECT, date_gaps))}, because",
    ]


PHRASES = _phrases()
WRONG = _with(Arm.BASELINE, Verdict.WRONG)
REFUSED = _with(Arm.GOVERNED, Verdict.REFUSED)


def _problems(readme: str) -> list[str]:
    results = readme.split("\n## Results\n", 1)[1].split("\n## ", 1)[0]
    problems = [f"not there: {phrase}" for phrase in PHRASES if phrase not in results]
    for heading, expected in (
        ("text-to-SQL, wrong:", WRONG),
        ("governed tools, refused:", REFUSED),
    ):
        named = re.findall(rf"^- \*\*(.+), {heading}\*\*", results, re.MULTILINE)
        if set(QUESTION_ID.findall(" ".join(named))) != expected:
            problems.append(f"{heading} {named}, not {sorted(expected)}")
    if set(QUESTION_ID.findall(results)) != WRONG | REFUSED | COMPARED:
        problems.append("it names another question, or leaves one out")
    for phrase in PHRASES:
        results = results.replace(phrase.strip("\n"), "")
    if unchecked := re.findall(r"\S*\d\S*", QUESTION_ID.sub("", results)):
        problems.append(f"numbers that nothing checks: {unchecked}")
    return problems


def test_the_results_are_those_of_the_newest_full_run() -> None:
    assert _problems(README) == []


@pytest.mark.parametrize(
    ("right", "wrong"),
    [
        ("2026-12-27 (UTC)", "2026-12-26 (UTC)"),
        ("`claude-sonnet-5-6` at medium", "`claude-sonnet-5-6` at high"),
        ("got 30 questions", "got 130 questions"),
        ("`980ccf7b530a…`", "`980ccf7b530b…`"),
        ("$1.64", "$1.649"),
        ("| 23 questions", "| 24 questions"),
        ("| 20 | 0 | 3 |", "| 20 | 1 | 2 |"),
        ("| 18 | 3 | 2 |", "| 18 | 2 | 3 |"),
        ("7 of 7 and text-to-SQL 6 of 6", "6 of 6 and text-to-SQL 7 of 7"),
        ("refused 7 of 7", "refused 17 of 7"),
        ("have 20 correct too", "have 23 correct too"),
        ("got 4 right and the governed tools 3,", "got 3 right and the governed tools 4,"),
        ("**q01 and q19, text", "**q02 and q19, text"),
        ("**q17, q18 and q22, gov", "**q16, q18 and q22, gov"),
        ("What the server offers", "It was right in 87% of cases. What the server offers"),
    ],
)
def test_a_wrong_or_an_unchecked_number_is_found(right: str, wrong: str) -> None:
    assert README.count(right) == 1
    assert _problems(README.replace(right, wrong)) != []


def test_the_local_files_it_links_exist() -> None:
    targets = re.findall(r"\]\((?!https?:|#)([^)#]+)", README)
    targets += re.findall(r'(?:src|srcset)="(?!https?:)([^"]+)"', README)
    assert {"docs/assets/demo.gif", "docs/assets/architecture.svg"} <= set(targets)
    assert [t for t in targets if not (ROOT / t).exists()] == []
