"""The files of a run, `evals/runs/<id>/`, and the checks on them.

    run.json                          what ran: model, effort, date, question set, build, code
    questions.yaml                    the question set as it was
    transcripts/<question>.<arm>.json one conversation: requests with tokens, and each step
    failed/<question>.<arm>.<n>.json  attempts a failure or Ctrl+C ended; they cost money too
    scores.json                       written by `run.py score`, from the files above

A file holds only the fields named here.
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import IO, Annotated, Any, Literal

import yaml
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, model_validator

from harness.answer import Submission
from harness.cost import Usage

SUBMIT_TOOL = "submit_answer"
_SECRET = re.compile(r"sk-ant-[A-Za-z0-9_-]+")
_FORM = ConfigDict(extra="forbid")
# The secrets this process has read. See `keep_out`.
_kept_out: set[str] = set()


class RunError(Exception):
    """A run's files are missing, malformed or do not belong together."""


class Arm(StrEnum):
    GOVERNED = "governed"
    BASELINE = "baseline"


class Ended(StrEnum):
    SUBMITTED = "submitted"
    # The model stopped without an answer.
    NO_ANSWER = "no_answer"
    # It reached the limit of requests or of output tokens.
    LIMIT = "limit"
    # The model's own safety system stopped it.
    SAFETY = "safety"
    # An API or platform failure. Not a verdict on the model.
    ERROR = "error"


class Request(BaseModel):
    model_config = _FORM
    model: str
    stop_reason: str | None
    usage: Usage


class Text(BaseModel):
    model_config = _FORM
    kind: Literal["text"] = "text"
    text: str


class Call(BaseModel):
    """A tool call with its result. `rule` is the server's refusal, from its audit log."""

    model_config = _FORM
    kind: Literal["call"] = "call"
    tool: str
    input: Any
    result: str
    is_error: bool = False
    rule: str | None = None


Usd = Annotated[Decimal, Field(ge=0)]


class Unpriced(BaseModel):
    """The answer of a model without a price. `run.py settle` fills in `actual_usd`."""

    model_config = _FORM
    request: int
    model: str
    # None if the answer had none that could be read.
    usage: Usage | None = None
    reserved_usd: Usd
    actual_usd: Usd | None = None


class Transcript(BaseModel):
    model_config = _FORM
    question: str
    arm: Arm
    ended: Ended
    # Why it ended as `error`: for an API error its type, status and request id, never its text.
    error: str | None = None
    requests: list[Request]
    steps: list[Text | Call]
    # What `spending.jsonl` held for it when it ended. Old runs have only token counts.
    booked_usd: Usd | None = None
    # The part of it that is only reserved, because nobody knows whether the request was billed.
    retained_usd: Usd = Decimal(0)
    unpriced: Unpriced | None = None

    @property
    def cost_usd(self) -> Decimal | None:
        """None for an old run. An unknown charge counts as reserved until it is settled."""
        if self.booked_usd is None or self.unpriced is None or self.unpriced.actual_usd is None:
            return self.booked_usd
        return self.booked_usd - self.unpriced.reserved_usd + self.unpriced.actual_usd

    @property
    def submission(self) -> Submission | None:
        """The submission the harness accepted. One with a wrong form came back as an error."""
        for step in reversed(self.steps):
            if isinstance(step, Call) and step.tool == SUBMIT_TOOL and not step.is_error:
                return Submission.model_validate(step.input)
        return None

    @property
    def server_rules(self) -> list[str]:
        """The rule of each refusal by the server, in order."""
        if self.arm is not Arm.GOVERNED:
            return []
        return [s.rule for s in self.steps if isinstance(s, Call) and s.is_error and s.rule]

    @model_validator(mode="after")
    def _ending_fits(self) -> Transcript:
        if (self.ended is Ended.SUBMITTED) != (self.submission is not None):
            raise ValueError(f"ended as {self.ended}, which does not fit its submission")
        if self.unpriced and self.booked_usd is None:
            raise ValueError("an unknown charge without a booked cost")
        return self


class RunInfo(BaseModel):
    model_config = _FORM
    id: str
    kind: Literal["dry", "full"]
    model: str
    effort: str
    started_at: AwareDatetime
    question_set_sha256: str
    build: str
    commit: str
    uncommitted_changes: bool
    sdk: str
    prompt_sha256: str
    tools_sha256: dict[Arm, str]
    limits: dict[str, int | float]
    served_metrics: list[str]
    questions: list[str]


@dataclass(frozen=True)
class Run:
    path: pathlib.Path
    info: RunInfo
    data: dict[str, Any]
    transcripts: dict[tuple[str, Arm], Transcript]
    failed: list[Transcript]

    @property
    def questions(self) -> list[dict[str, Any]]:
        return [q for q in self.data["questions"] if q["id"] in self.info.questions]


def write_json(path: pathlib.Path, document: BaseModel | dict[str, Any]) -> None:
    if isinstance(document, BaseModel):
        document = document.model_dump(mode="json")
    write_text(path, json.dumps(document, indent=1, ensure_ascii=False) + "\n")


def write_text(path: pathlib.Path, text: str) -> None:
    """How the harness writes a file; `append_line` is the other way. Raises `RunError` when the
    text holds a secret of this run, or anything like an API key."""
    _check_no_secret(path.name, text)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def append_line(file: IO[str], line: str) -> None:
    """Add a line and wait until it is on the disk."""
    _check_no_secret(pathlib.Path(file.name).name, line)
    file.write(line + "\n")
    file.flush()
    os.fsync(file.fileno())


def keep_out(secret: str) -> None:
    """From here on, no file may hold this value, and `redacted` removes it."""
    # As it is, and as JSON and Python write it.
    quoted = (json.dumps(secret), json.dumps(secret, ensure_ascii=False), repr(secret))
    _kept_out.update((secret, *(form[1:-1] for form in quoted)))


def redacted(text: str) -> str:
    """For the terminal, where an error of a library can quote anything."""
    for secret in sorted(_kept_out, key=len, reverse=True):
        text = text.replace(secret, "[removed]")
    return _SECRET.sub("[removed]", text)


def _check_no_secret(name: str, text: str) -> None:
    if redacted(text) != text:
        raise RunError(f"{name} was not written: it holds something like an API key or a password")


def transcript_file(run: pathlib.Path, question: str, arm: Arm) -> pathlib.Path:
    return run / "transcripts" / f"{question}.{arm}.json"


def _read[T: BaseModel](path: pathlib.Path, form: type[T]) -> T:
    try:
        return form.model_validate_json(path.read_bytes())
    except OSError as exc:
        raise RunError(f"cannot read {path}: {exc.strerror}") from exc
    except ValidationError as exc:
        # Without the values: a transcript that does not fit the form can hold anything.
        places = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['type']}" for e in exc.errors())
        raise RunError(f"{path} is not valid: {places}") from None


def load_run(path: pathlib.Path) -> Run:
    """The run, once its files fit together. `incomplete` says what a sound run still lacks."""
    path = path.resolve()
    info = _read(path / "run.json", RunInfo)
    if info.id != path.name:
        raise RunError(f"{path} holds the run {info.id}")
    try:
        questions = (path / "questions.yaml").read_bytes()
    except OSError as exc:
        raise RunError(f"cannot read {path / 'questions.yaml'}: {exc.strerror}") from exc
    if hashlib.sha256(questions).hexdigest() != info.question_set_sha256:
        raise RunError(f"{path}: questions.yaml is not the set that run.json names")
    data = yaml.safe_load(questions)
    if unknown := set(info.questions) - {q["id"] for q in data["questions"]}:
        raise RunError(f"{path}: not in the question set: {', '.join(sorted(unknown))}")

    transcripts = {}
    for file in sorted((path / "transcripts").glob("*.json")):
        found = _read(file, Transcript)
        if file != transcript_file(path, found.question, found.arm):
            raise RunError(f"{file} holds {found.question} of the {found.arm} arm")
        if found.question not in info.questions or found.ended is Ended.ERROR:
            raise RunError(f"{file} does not belong to the run's transcripts")
        transcripts[found.question, found.arm] = found
    failed = [_read(file, Transcript) for file in sorted((path / "failed").glob("*.json"))]
    if any(attempt.ended is not Ended.ERROR for attempt in failed):
        raise RunError(f"{path}: failed/ holds an attempt that did not fail")
    for transcript in [*transcripts.values(), *failed]:
        if other := {r.model for r in transcript.requests} - {info.model}:
            raise RunError(
                f"{path}: {transcript.question} was answered by {', '.join(sorted(other))}"
            )
    return Run(path, info, data, transcripts, failed)


def incomplete(run: Run) -> list[str]:
    """The conversations a run still needs."""
    wanted = [(question, arm) for question in run.info.questions for arm in Arm]
    return [
        f"{question} {arm}" for question, arm in wanted if (question, arm) not in run.transcripts
    ]
