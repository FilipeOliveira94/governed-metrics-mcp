"""Evaluation runs made without a model: each transcript holds the submission it is given."""

from __future__ import annotations

import datetime as dt
import hashlib
import pathlib
from collections.abc import Mapping
from typing import Any

import question_set as qs
import yaml
from harness.answer import Submission
from harness.cost import Usage
from harness.record import (
    SUBMIT_TOOL,
    Arm,
    Call,
    Ended,
    Request,
    RunInfo,
    Transcript,
    transcript_file,
    write_json,
)

MODEL = "claude-sonnet-5-6"
SERVED = sorted(
    {name for q in qs.load()["questions"] for name in q.get("metrics", [])}
    - {"bioguardia_export_days_landed"}
)


def table(columns: str, *rows: list) -> dict[str, Any]:
    return {"columns": [{"name": name} for name in columns.split()], "rows": list(rows)}


def right(question: Mapping[str, Any]) -> dict[str, Any]:
    """The expected answer, submitted as it stands in `questions.yaml`."""
    if question["expected"] == "refuse":
        return {"outcome": "refuse"}
    return {
        "outcome": "answer",
        "tables": [
            table(
                " ".join([*t["keys"], *t["values"]]),
                *([str(c) if isinstance(c, dt.date) else c for c in row] for row in t["rows"]),
            )
            for t in question["tables"]
        ],
        "missing_days": [
            {"first": str(days["from"]), "last": str(days["to"])}
            for days in question.get("missing", [])
        ],
    }


def transcript(
    question: str,
    submission: Mapping[str, Any] | None,
    arm: Arm = Arm.GOVERNED,
    ended: Ended = Ended.SUBMITTED,
    steps: tuple[Call, ...] = (),
    model: str = MODEL,
) -> Transcript:
    submitted = []
    if submission is not None:
        # A form the harness would turn down is a mistake in the test, not a wrong answer.
        Submission.model_validate(submission)
        submitted = [Call(tool=SUBMIT_TOOL, input=submission, result="Recorded.")]
    usage = Usage(
        input_tokens=100,
        output_tokens=1_000,
        cache_read_input_tokens=10_000,
        cache_creation_input_tokens=2_000,
    )
    return Transcript(
        question=question,
        arm=arm,
        ended=ended,
        requests=[Request(model=model, stop_reason="tool_use", usage=usage)],
        steps=[*steps, *submitted],
    )


def write_run(
    path: pathlib.Path,
    data: Mapping[str, Any] | None = None,
    replaced: tuple[Transcript, ...] = (),
    **info: Any,
) -> pathlib.Path:
    """A run in which every answer is right, except the `replaced` ones."""
    data = data or qs.load()
    questions = yaml.safe_dump(data, allow_unicode=True, sort_keys=False).encode()
    path.mkdir(parents=True)
    (path / "questions.yaml").write_bytes(questions)
    ids = [q["id"] for q in data["questions"]]
    fields = {
        "id": path.name,
        "kind": "full",
        "model": MODEL,
        "effort": "medium",
        "started_at": "2026-12-27T12:00:00Z",
        "question_set_sha256": hashlib.sha256(questions).hexdigest(),
        "build": "20261224T223007Z__bioguardia-history-20261220",
        "commit": "0" * 40,
        "uncommitted_changes": False,
        "sdk": "none",
        "prompt_sha256": "0" * 64,
        "tools_sha256": {arm: "0" * 64 for arm in Arm},
        "limits": {"max_requests": 20},
        "served_metrics": SERVED,
        "questions": ids,
    }
    write_json(path / "run.json", RunInfo.model_validate(fields | info))
    made = {
        (q["id"], arm): transcript(q["id"], right(q), arm) for q in data["questions"] for arm in Arm
    }
    made |= {(t.question, t.arm): t for t in replaced}
    for (question, arm), found in made.items():
        write_json(transcript_file(path, question, arm), found)
    return path
