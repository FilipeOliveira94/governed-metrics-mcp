"""Makes a run: asks every question in both arms, and records each conversation as it ends.

A run stops at the first failure that is not the model's, and `--resume` goes on from there. A
question with a recorded answer is never asked again.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import pathlib
import subprocess
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, suppress
from decimal import Decimal
from typing import Any, Literal

import question_set as qs
import yaml

from governed_metrics_mcp.policy.limits import LIMITS
from governed_metrics_mcp.semantic.catalog import Catalog
from harness.api import EFFORT, MAX_OUTPUT_TOKENS, MODEL, SDK, Api
from harness.arms import MAX_CHARACTERS, Arm
from harness.conversation import MAX_REQUESTS, converse, tools_of
from harness.data import ROOT, sample_arms, trino_arms
from harness.prompt import system_prompt
from harness.record import Arm as ArmName
from harness.record import (
    Ended,
    Run,
    RunError,
    RunInfo,
    Transcript,
    incomplete,
    load_run,
    transcript_file,
    write_json,
    write_text,
)
from harness.results import cost, score_sheet
from harness.spending import SPENDING_FILE, Spending

# The demo question, a filter with a ranking, an ambiguous one, one with no data, and a refusal.
# The sample has the same answers as the full data for all five.
DRY_QUESTIONS = ("q01", "q03", "q19", "q21", "q30")
# What Filipe approved for all runs of a kind together (2026-12-25).
MOST_USD = {"dry": Decimal(5), "full": Decimal(12)}
Kind = Literal["dry", "full"]
OpenArms = Callable[
    [Mapping[str, Any], pathlib.Path],
    AbstractAsyncContextManager[tuple[Catalog, dict[ArmName, Arm]]],
]
_ARMS: Mapping[Kind, OpenArms] = {"dry": sample_arms, "full": trino_arms}


class Stopped(Exception):
    """The run is not complete. What it has is recorded."""


async def make_run(
    kind: Kind,
    limit: Decimal,
    runs: pathlib.Path,
    connect: Callable[[Spending], Api],
    resume: str | None = None,
    say: Callable[[str], None] = print,
    pause_after: int | None = None,
) -> Run:
    """The complete run, scored. `connect` gives the API client that spends from the limit.

    `pause_after` stops it once the first questions of the set, that many, have both answers.
    """
    if not 0 < limit <= MOST_USD[kind]:
        raise RunError(f"the limit for {kind} runs is above 0 and at most {MOST_USD[kind]} USD")
    questions = qs.QUESTIONS_PATH.read_bytes()
    data = yaml.safe_load(questions)
    system = system_prompt(data["reference_date"])
    with tempfile.TemporaryDirectory() as folder:
        async with _ARMS[kind](data, pathlib.Path(folder) / "audit.jsonl") as (catalog, arms):
            info = _info(kind, runs, questions, data, system, catalog, arms)
            if info.uncommitted_changes:
                raise RunError("commit first: a run records the code that made it")
            with Spending(runs / SPENDING_FILE, kind, resume or info.id, limit) as spending:
                spending.require_settled()
                path = _start(runs, info, questions, resume)
                api = connect(spending)
                try:
                    await _ask_all(api, spending, arms, system, data, path, say, pause_after)
                finally:
                    try:
                        await api.close()
                    finally:
                        # Also when the run stopped: CI scores every run that is committed.
                        run = load_run(path)
                        write_json(path / "scores.json", score_sheet(run))
                        say(f"{kind} runs have cost {spending.spent:.4f} USD of {limit} so far")
                        if problem := spending.unknown_charge:
                            say(f"{problem}, which counts as reserved until it is settled")
    return run


async def _ask_all(
    api: Api,
    spending: Spending,
    arms: Mapping[ArmName, Arm],
    system: str,
    data: Mapping[str, Any],
    path: pathlib.Path,
    say: Callable[[str], None],
    pause_after: int | None,
) -> None:
    recorded = load_run(path)
    texts = {q["id"]: q["question"] for q in data["questions"]}
    for question, name in _order(recorded.info.questions[:pause_after]):
        if (question, name) in recorded.transcripts:
            continue
        found = await _ask_one(
            api, spending, arms[name], name, system, question, texts[question], path
        )
        _save(path, found)
        if found.ended is Ended.ERROR:
            raise Stopped(
                f"stopped at {question} {name}: {found.error}. Go on with --resume {path.name}"
            )
        say(f"{question} {name}: {found.ended}, {len(found.requests)} requests")
    if pause_after is not None and incomplete(load_run(path)):
        questions = "question" if pause_after == 1 else "questions"
        raise Stopped(
            f"paused after {pause_after} {questions}, as asked. Go on with --resume {path.name}"
        )


async def _ask_one(
    api: Api,
    spending: Spending,
    arm: Arm,
    name: ArmName,
    system: str,
    question: str,
    text: str,
    path: pathlib.Path,
) -> Transcript:
    """The conversation with its cost. An interrupted one is saved here, and its error goes on."""
    spent, retained = spending.spent, spending.retained

    def account(transcript: Transcript) -> None:
        transcript.booked_usd = spending.spent - spent
        transcript.retained_usd = spending.retained - retained
        transcript.unpriced = spending.unpriced

    def interrupted(transcript: Transcript) -> None:
        account(transcript)
        # What stopped the conversation matters more than a refused record, whose cost is saved.
        with suppress(RunError):
            _save(path, transcript)

    found = await converse(api, arm, name, system, question, text, interrupted)
    account(found)
    return found


def _save(run: pathlib.Path, found: Transcript) -> None:
    """Writes the record. When it holds a secret, its cost is written alone and the error goes on:
    the money was spent all the same."""
    failed = _failed_file(run, found.question, found.arm)
    done = found.ended is not Ended.ERROR
    try:
        write_json(transcript_file(run, found.question, found.arm) if done else failed, found)
    except RunError:
        without = {
            "ended": Ended.ERROR,
            "error": "not recorded: it held something like an API key or a password",
            "requests": [],
            "steps": [],
        }
        write_json(failed, found.model_copy(update=without))
        raise


def _order(questions: Sequence[str]) -> Iterator[tuple[str, ArmName]]:
    """The arm that goes first alternates."""
    for number, question in enumerate(questions):
        for name in list(ArmName) if number % 2 == 0 else reversed(ArmName):
            yield question, name


def _failed_file(run: pathlib.Path, question: str, name: ArmName) -> pathlib.Path:
    folder = run / "failed"
    number = len(list(folder.glob(f"{question}.{name}.*.json"))) + 1
    return folder / f"{question}.{name}.{number}.json"


def _info(
    kind: Kind,
    runs: pathlib.Path,
    questions: bytes,
    data: Mapping[str, Any],
    system: str,
    catalog: Catalog,
    arms: Mapping[ArmName, Arm],
) -> RunInfo:
    now = dt.datetime.now(dt.UTC).replace(microsecond=0)
    commit, uncommitted = _code()
    every = [q["id"] for q in data["questions"]]
    return RunInfo(
        id=_new_id(runs, f"{now:%Y-%m-%d}-{kind}"),
        kind=kind,
        model=MODEL,
        effort=EFFORT,
        started_at=now,
        question_set_sha256=hashlib.sha256(questions).hexdigest(),
        build=catalog.build.id,
        commit=commit,
        uncommitted_changes=uncommitted,
        sdk=SDK,
        prompt_sha256=_sha256(system),
        tools_sha256={name: _sha256(json.dumps(tools_of(arm))) for name, arm in arms.items()},
        limits={
            "max_requests": MAX_REQUESTS,
            "max_output_tokens": MAX_OUTPUT_TOKENS,
            "max_rows": LIMITS.max_rows,
            "max_sql_result_characters": MAX_CHARACTERS,
            "timeout_seconds": LIMITS.timeout_seconds,
            "max_scan_bytes": LIMITS.max_scan_bytes,
        },
        served_metrics=sorted(map(str, catalog.metrics)),
        questions=list(DRY_QUESTIONS) if kind == "dry" else every,
    )


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _new_id(runs: pathlib.Path, base: str) -> str:
    number = 1
    while (runs / (name := base if number == 1 else f"{base}-{number}")).exists():
        number += 1
    return name


def _git(*arguments: str) -> str:
    done = subprocess.run(  # noqa: S603
        ["git", *arguments],  # noqa: S607
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode:
        raise RunError(f"git {arguments[0]} failed, so the code of the run is not known")
    return done.stdout.strip()


# Everything but the files that runs write.
_CODE = ("--", ".", ":!evals/runs")


def _code() -> tuple[str, bool]:
    """The commit, and whether the code differs from it."""
    return _git("rev-parse", "HEAD"), bool(_git("status", "--porcelain", *_CODE))


def _same_code(commit: str) -> bool:
    """Whether the code is the one of `commit`. Runs may have been committed since."""
    return not _git("diff", "--name-only", commit, "HEAD", *_CODE)


def _start(runs: pathlib.Path, info: RunInfo, questions: bytes, resume: str | None) -> pathlib.Path:
    """The folder of the new run, or of the one to go on with, if nothing has changed since."""
    if resume is None:
        path = runs / info.id
        write_text(path / "questions.yaml", questions.decode())
        write_json(path / "run.json", info)
        return path
    path = runs / resume
    earlier = load_run(path)
    if not incomplete(earlier):
        raise RunError(f"{resume} is complete")
    now = info.model_dump(exclude={"id", "started_at", "commit"})
    before = earlier.info.model_dump(exclude={"id", "started_at", "commit"})
    changed = [name for name in now if now[name] != before[name]]
    if not _same_code(earlier.info.commit):
        changed.append("code")
    if changed:
        raise RunError(f"{resume} cannot go on, because this changed: {', '.join(changed)}")
    return path


def summary(run: Run) -> str:
    """What the run cost, and what a full run would at the same cost per conversation.

    The demo question is asked once in either; the others stand for the rest of the set. A full run
    costs more than that: its lists of metrics and tables are longer than the sample's.
    """
    lines = [f"{run.info.id}: {cost(run, [*run.transcripts.values(), *run.failed]):.4f} USD"]
    estimate = Decimal(0)
    rest = len(run.data["questions"]) - 1
    for name in ArmName:
        mine = {q: cost(run, [t]) for (q, arm), t in run.transcripts.items() if arm is name}
        lines.append(f"  {name}: {sum(mine.values()):.4f} USD for {len(mine)} questions")
        demo = mine.pop(DRY_QUESTIONS[0])
        estimate += demo + rest * sum(mine.values()) / len(mine)
    if run.info.kind == "dry":
        lines.append(
            f"  a full run at this cost per question: {estimate:.2f} USD, before the longer lists"
            " of metrics and tables"
        )
    return "\n".join(lines)
