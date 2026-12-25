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


def scores(run: Run) -> dict[tuple[str, Arm], Score]:
    questions = {q["id"]: q for q in run.data["questions"]}
    return {
        (question, arm): score(questions[question], transcript, run.data["data_range"])
        for (question, arm), transcript in run.transcripts.items()
    }


def usage(transcripts: Sequence[Transcript]) -> Usage:
    return total(request.usage for t in transcripts for request in t.requests)


def cost(run: Run, transcripts: Sequence[Transcript]) -> Decimal:
    return cost_usd(run.info.model, usage(transcripts))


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
    }


def _scored_part(question: Mapping[str, Any] | None) -> str:
    if question is None:
        return "none"
    part = {name: question.get(name) for name in _SCORED_FIELDS}
    # The name of the SQL file changes nothing for the reader or the score.
    part["tables"] = [
        {name: table[name] for name in ("keys", "values", "rows")}
        for table in question.get("tables", [])
    ]
    return json.dumps(part, default=str, ensure_ascii=False)


def changes(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[Change]:
    """The questions that differ, and `today` when it does: it moves the meaning of them all."""
    found = []
    if before["reference_date"] != after["reference_date"]:
        old, new = ({"question": f"Today is {d['reference_date']}"} for d in (before, after))
        found.append(Change("reference_date", str(after["reference_date"]), old, new))
    old_ones, new_ones = ({q["id"]: q for q in d["questions"]} for d in (before, after))
    for name in sorted(old_ones.keys() | new_ones.keys()):
        old, new = old_ones.get(name), new_ones.get(name)
        if _scored_part(old) != _scored_part(new):
            version = hashlib.sha256(_scored_part(new).encode()).hexdigest()[:12]
            found.append(Change(name, version, old, new))
    return found


def run_before(run: Run) -> Run | None:
    """The last complete full run that started before this one."""
    earlier = [
        other
        for file in run.path.parent.glob("*/run.json")
        if file.parent.resolve() != run.path.resolve()
        and (other := load_run(file.parent)).info.kind == "full"
        and other.info.started_at < run.info.started_at
        and not incomplete(other)
    ]
    return max(earlier, key=lambda other: other.info.started_at, default=None)


def load_reasons(path: pathlib.Path) -> dict[tuple[str, str], str]:
    """`changes.yaml`: the reason for each change, by question and version."""
    entries = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    return {
        (entry["question"], str(entry["version"])): entry["reason"].strip()
        for entry in entries
        if (entry.get("reason") or "").strip()
    }
