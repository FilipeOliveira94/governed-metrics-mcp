"""The release check: the newest full run is not lower than an earlier one on the same questions.

By hand, before a release, and not in CI: a lower run has to be recorded too, and a failing CI would
keep it out. Runs are scored again here, all with today's scorer.
"""

from __future__ import annotations

import pathlib
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from harness.record import Arm, Run, incomplete
from harness.results import ARM_NAMES, changes, publishing_problems, recorded_runs, scores
from harness.score import Verdict


@dataclass(frozen=True)
class Tally:
    """What one arm did in a run. `refused` is among the questions that have an answer."""

    correct: int
    wrong: int
    refused: int
    right_refusals: int
    to_refuse: int

    def __str__(self) -> str:
        return (
            f"{self.correct} correct, {self.wrong} wrong, {self.refused} refused;"
            f" {self.right_refusals} of {self.to_refuse} refused as they should be"
        )

    def lower_than(self, other: Tally, name: str) -> list[str]:
        """Each way this one is lower than the run `name`. None makes up for another."""
        found = []
        if self.correct < other.correct:
            found.append(("fewer correct answers", self.correct, other.correct))
        if self.wrong > other.wrong:
            found.append(("more wrong answers", self.wrong, other.wrong))
        if self.right_refusals < other.right_refusals:
            found.append(("fewer right refusals", self.right_refusals, other.right_refusals))
        return [f"{what} than {name}: {mine}, not {theirs}" for what, mine, theirs in found]


def tally(run: Run, arm: Arm) -> Tally:
    found = scores(run)
    counts = {
        expected: Counter(
            found[q["id"], arm].verdict for q in run.questions if q["expected"] == expected
        )
        for expected in ("answer", "refuse")
    }
    answers, refusals = counts["answer"], counts["refuse"]
    return Tally(
        correct=answers[Verdict.CORRECT],
        wrong=answers[Verdict.WRONG],
        refused=answers[Verdict.REFUSED],
        right_refusals=refusals[Verdict.REFUSED],
        to_refuse=refusals.total() - refusals[Verdict.NOT_SCORED],
    )


def release_check(runs: pathlib.Path, current: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """What to print, and why a release may not go out: empty when it may."""
    compared: list[Run] = []
    notes = []
    for run in recorded_runs(runs):
        if run.info.kind != "full":
            continue
        if incomplete(run):
            notes.append(f"Not compared: {run.info.id}, it is not complete")
        elif problems := publishing_problems(run):
            notes.append(f"Not compared: {run.info.id}, {'; '.join(problems)}")
        elif changes(run.data, current):
            notes.append(f"Not compared: {run.info.id}, it asked other questions")
        else:
            compared.append(run)
    if not compared:
        return notes, ["there is no full run on the current questions, and a release needs one"]

    *earlier, newest = compared
    lines = [line for run in reversed(compared) for line in _described(run)]
    if not earlier:
        lines.append("There is no earlier full run on the same questions to compare it with.")
    mine = tally(newest, Arm.GOVERNED)
    problems = [
        f"{newest.info.id} has {how}"
        for run in earlier
        for how in mine.lower_than(tally(run, Arm.GOVERNED), run.info.id)
    ]
    return lines + notes, problems


def _described(run: Run) -> list[str]:
    info = run.info
    head = f"{info.id}: {info.started_at.date()}, {info.model}, code {info.commit[:7]}"
    return [head, *(f"  {ARM_NAMES[arm]}: {tally(run, arm)}" for arm in Arm)]
