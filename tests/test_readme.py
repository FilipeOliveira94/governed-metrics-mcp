"""GMM-18: the README's evaluation numbers are those of the newest full run.

The run is scored again here from its transcripts, so neither the report nor `scores.json` can hide
a wrong number. A PR that changes only the README skips CI's tests; the run on `main` has them.
"""

from __future__ import annotations

import pathlib
import re

import pytest
from harness.record import Arm
from harness.release import tally
from harness.results import ARM_NAMES, publishing_problems, recorded_runs, score_sheet

ROOT = pathlib.Path(__file__).parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
RUN = [r for r in recorded_runs(ROOT / "evals" / "runs") if not publishing_problems(r)][-1]


def _expected() -> dict[str, str]:
    """Each fact with the text the results section has to hold."""
    info = RUN.info
    by_arm = {arm: tally(RUN, arm) for arm in Arm}
    first = by_arm[Arm.GOVERNED]
    answerable = first.correct + first.wrong + first.refused
    facts = {
        "report": f"(evals/reports/{info.id}.md)",
        "date": f"on {info.started_at:%Y-%m-%d} (UTC)",
        "model": f"`{info.model}` at {info.effort} effort",
        "question set": f"sha256 `{info.question_set_sha256[:12]}…`",
        "questions": f"{len(info.questions)} questions",
        "answerable": f"| {answerable} questions with a known answer |",
        "to refuse": f"The other {len(info.questions) - answerable} questions",
        "cost": f"${float(score_sheet(RUN)['cost_usd']):.2f}",
    }
    for arm, t in by_arm.items():
        facts[f"{arm} scores"] = f"| {ARM_NAMES[arm]} | {t.correct} | {t.wrong} | {t.refused} |"
        facts[f"{arm} refusals"] = f"{t.right_refusals} of {t.to_refuse}"
    return facts


EXPECTED = _expected()


def _missing(readme: str) -> set[str]:
    results = readme.split("\n## Results\n", 1)[1].split("\n## ", 1)[0]
    return {fact for fact, text in EXPECTED.items() if text not in results}


def test_the_results_are_those_of_the_newest_full_run() -> None:
    assert _missing(README) == set()


@pytest.mark.parametrize("fact", EXPECTED)
def test_a_changed_number_is_found(fact: str) -> None:
    text = EXPECTED[fact]
    last = [m.start() for m in re.finditer(r"\d", text)][-1]
    changed = text[:last] + str((int(text[last]) + 1) % 10) + text[last + 1 :]
    assert fact in _missing(README.replace(text, changed))


def test_the_local_files_it_links_exist() -> None:
    targets = re.findall(r"\]\((?!https?:|#)([^)#]+)", README)
    targets += re.findall(r'(?:src|srcset)="(?!https?:)([^"]+)"', README)
    assert {"docs/assets/demo.gif", "docs/assets/architecture.svg"} <= set(targets)
    assert [t for t in targets if not (ROOT / t).exists()] == []
