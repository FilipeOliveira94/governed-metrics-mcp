"""The scores and cost of a whole run, and what changed in the questions since the last one."""

from __future__ import annotations

import hashlib
import json
import pathlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import yaml

from harness.cost import Usage, cost_usd, total
from harness.record import Arm, Run, Transcript, incomplete, load_run
from harness.score import Score, score

ARM_NAMES = {Arm.GOVERNED: "Governed tools", Arm.BASELINE: "Text-to-SQL"}
# Not `reading`: it explains a question to people and changes no score.
_SCORED_FIELDS = ("question", "expected", "match", "metrics", "period", "missing", "rule")


@dataclass(frozen=True)
class Change:
    """A question or answer that is not the one of the run before. None is one that was not there.

    `version` is what `changes.yaml` names, so that a reason covers one change and no later one.
    """

    question: str
    version: str
    before: Mapping[str, Any] | None
    after: Mapping[str, Any] | None

    @property
    def fields(self) -> list[str]:
        """What differs, when the question was there before and still is."""
        if self.before is None or self.after is None:
            return []
        old, new = _scored_part(self.before), _scored_part(self.after)
        return [name for name in old if old[name] != new[name]]


def scores(run: Run) -> dict[tuple[str, Arm], Score]:
    questions = {q["id"]: q for q in run.data["questions"]}
    return {
        (question, arm): score(questions[question], transcript, run.data["data_range"])
        for (question, arm), transcript in run.transcripts.items()
    }


def usage(transcripts: Sequence[Transcript]) -> Usage:
    return total(request.usage for t in transcripts for request in t.requests)


def cost(run: Run, transcripts: Sequence[Transcript]) -> Decimal:
    """From the run's own files alone. An old run has no booked cost, only its tokens."""
    booked = [t.cost_usd for t in transcripts if t.cost_usd is not None]
    old = [t for t in transcripts if t.cost_usd is None]
    return sum(booked, cost_usd(run.info.model, usage(old)) if old else Decimal(0))


def has_unpriced_charge(run: Run) -> bool:
    return any(t.unpriced and t.unpriced.actual_usd is None for t in run.failed)


def score_sheet(run: Run) -> dict[str, Any]:
    """What `scores.json` holds. CI works it out again from the transcripts and compares."""
    found = scores(run)
    everything = [*run.transcripts.values(), *run.failed]
    return {
        "run": run.info.id,
        "conversations": [
            {
                "question": question,
                "arm": arm,
                "verdict": found[question, arm].verdict,
                "reason": found[question, arm].reason,
                "refused_by": found[question, arm].refused_by,
                "server_refusals": transcript.server_rules,
                "requests": len(transcript.requests),
                "usage": usage([transcript]).model_dump(),
                "cost_usd": str(cost(run, [transcript])),
            }
            for (question, arm), transcript in run.transcripts.items()
        ],
        "failed_attempts": len(run.failed),
        "usage": usage(everything).model_dump(),
        "cost_usd": str(cost(run, everything)),
        **({"unpriced_charge": True} if has_unpriced_charge(run) else {}),
    }


def _scored_part(question: Mapping[str, Any]) -> dict[str, Any]:
    part = {name: question.get(name) for name in _SCORED_FIELDS}
    # The name of the SQL file changes nothing for the reader or the score.
    part["tables"] = [
        {name: table[name] for name in ("keys", "values", "rows")}
        for table in question.get("tables", [])
    ]
    return part


def _as_json(value: object) -> str:
    return json.dumps(value, default=str, ensure_ascii=False)


def _entries(data: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    """The questions, after the two header fields that move the meaning or the score of them all."""
    header = {name: {"question": _as_json(data[name])} for name in ("reference_date", "data_range")}
    return header | {q["id"]: q for q in data["questions"]}


def changes(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[Change]:
    old_ones, new_ones = _entries(before), _entries(after)
    found = []
    for name in dict.fromkeys([*new_ones, *old_ones]):
        old, new = old_ones.get(name), new_ones.get(name)
        texts = [_as_json(_scored_part(side)) if side else "none" for side in (old, new)]
        if texts[0] != texts[1]:
            version = hashlib.sha256(texts[1].encode()).hexdigest()[:12]
            found.append(Change(name, version, old, new))
    return found


def publishing_problems(run: Run) -> list[str]:
    """Why the numbers of this run may not be published."""
    problems = []
    if run.info.kind != "full":
        problems.append("it is a dry run")
    if len(run.info.questions) != len(run.data["questions"]):
        problems.append("it does not cover the whole question set")
    if missing := incomplete(run):
        problems.append(f"it is not complete: {', '.join(missing)}")
    if run.info.uncommitted_changes:
        problems.append("it ran with uncommitted changes")
    if not run.data["review"]["reviewed_by"]:
        problems.append("nobody has reviewed the expected answers")
    return problems


def recorded_runs(folder: pathlib.Path) -> list[Run]:
    """Every run in `evals/runs/`, the oldest first."""
    found = [load_run(file.parent) for file in folder.glob("*/run.json")]
    return sorted(found, key=lambda run: run.info.started_at)


def run_before(run: Run) -> Run | None:
    """The run to compare the questions with, so that no change goes unlisted.

    The last one before this that could be published. Without one, the first dry run: whoever
    changed a question after it could have seen its answers.
    """
    earlier = [
        other
        for other in recorded_runs(run.path.parent)
        if other.info.started_at < run.info.started_at
    ]
    if published := [other for other in earlier if not publishing_problems(other)]:
        return published[-1]
    return next((other for other in earlier if other.info.kind == "dry"), None)


def load_reasons(path: pathlib.Path) -> dict[tuple[str, str], str]:
    """`changes.yaml`: the reason for each change, by question and version."""
    entries = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    return {
        (entry["question"], str(entry["version"])): entry["reason"].strip()
        for entry in entries
        if (entry.get("reason") or "").strip()
    }
