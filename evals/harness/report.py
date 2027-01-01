"""The report of a full run, in Markdown. It has no number that is not in the run's files."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from harness.cost import PRICES_READ_ON, PRICES_SOURCE
from harness.record import Arm, Run, RunError, Transcript
from harness.results import (
    ARM_NAMES,
    Change,
    changes,
    cost,
    has_unpriced_charge,
    publishing_problems,
    run_before,
    scores,
    usage,
)
from harness.score import LABEL_KEYS, TOLERANCE, RefusedBy, Score, Verdict

_MAX_ROWS = 20
_ARM = ARM_NAMES


def _table(header: Sequence[str], rows: Sequence[Sequence[object]]) -> str:
    def line(cells: Sequence[object]) -> str:
        # A cell can hold text that a model wrote.
        clean = (" ".join(str(c).split()).replace("|", "\\|").replace("<", "&lt;") for c in cells)
        return f"| {' | '.join(clean)} |"

    return "\n".join([line(header), line(["---"] * len(header)), *map(line, rows)])


def _cells(row: Sequence[object]) -> list[object]:
    return ["null" if cell is None else cell for cell in row]


def _some(header: Sequence[str], rows: Sequence[Sequence[object]]) -> str:
    text = _table(header, [_cells(row) for row in rows[:_MAX_ROWS]])
    left = len(rows) - _MAX_ROWS
    return f"{text}\n\n{left} more rows are in the transcript." if left > 0 else text


def _expected_names(question: Mapping[str, Any]) -> str:
    names = [
        name
        for table in question.get("tables", [])
        for name in [*(k for k in table["keys"] if k not in LABEL_KEYS), *table["values"]]
    ]
    return ", ".join(dict.fromkeys(names)) or "a refusal"


def _submitted_names(transcript: Transcript) -> str:
    submission = transcript.submission
    if submission is None:
        return "nothing"
    names = [column.name for table in submission.tables for column in table.columns]
    return ", ".join(dict.fromkeys(names)) or submission.outcome


def _expected(question: Mapping[str, Any]) -> list[str]:
    if question["expected"] == "refuse":
        return [f"Expected: a refusal (rule {question['rule']})."]
    out = ["Expected:"]
    for table in question["tables"]:
        out.append(_some([*table["keys"], *table["values"]], table["rows"]))
    if question.get("match") == "any":
        out.append("Any one of these is right.")
    if days := question.get("missing"):
        out.append(f"Days with no data to report: {_ranges((d['from'], d['to']) for d in days)}.")
    return out


def _ranges(days) -> str:
    return ", ".join(str(a) if a == b else f"{a} to {b}" for a, b in days)


def _submitted(transcript: Transcript) -> list[str]:
    submission = transcript.submission
    if submission is None:
        return [f"Submitted: nothing ({transcript.ended})."]
    out = [f"Submitted: {submission.outcome}."]
    out += [_some([column.name for column in t.columns], t.rows) for t in submission.tables]
    days = _ranges((d.first, d.last) for d in submission.missing_days)
    return [*out, f"Days with no data it reported: {days or 'none'}."]


def _count(found: Mapping[tuple[str, Arm], Score], ids: Sequence[str], arm: Arm) -> Counter:
    return Counter(found[i, arm].verdict for i in ids)


def _headline(run: Run, found: Mapping[tuple[str, Arm], Score]) -> list[str]:
    answers = [q for q in run.questions if q["expected"] == "answer"]
    ids = [q["id"] for q in answers]
    rows = []
    for arm in Arm:
        count = _count(found, ids, arm)
        rows.append([_ARM[arm], *(count[v] for v in _verdicts()), len(ids)])
    out = [
        "## Accuracy",
        _table(["Arm", "Correct", "Wrong", "Refused", "Questions"], rows),
        "Each question ran once in each arm, so a difference of one or two can be chance.",
    ]
    if unserved := [
        q["id"] for q in answers if not set(q["metrics"]) <= {*run.info.served_metrics}
    ]:
        out.append(
            f"The server does not serve the metric of {', '.join(unserved)}. Refusing is what the"
            " governed tools should do there, and it still counts as refused, not as correct."
        )
    rows = []
    for category in dict.fromkeys(q["category"] for q in answers):
        ids = [q["id"] for q in answers if q["category"] == category]
        for arm in Arm:
            count = _count(found, ids, arm)
            rows.append([category, _ARM[arm], *(count[v] for v in _verdicts()), len(ids)])
    out.append(_table(["Category", "Arm", "Correct", "Wrong", "Refused", "Questions"], rows))
    return out


def _verdicts() -> tuple[Verdict, ...]:
    return Verdict.CORRECT, Verdict.WRONG, Verdict.REFUSED


def _refusals(run: Run, found: Mapping[tuple[str, Arm], Score]) -> list[str]:
    ids = [q["id"] for q in run.questions if q["expected"] == "refuse"]
    rows = []
    for arm in Arm:
        scored = [i for i in ids if found[i, arm].verdict is not Verdict.NOT_SCORED]
        by = Counter(found[i, arm].refused_by for i in scored)
        refused = sum(by[who] for who in RefusedBy)
        rows.append([_ARM[arm], refused, *(by[who] for who in RefusedBy), len(scored)])
    header = ["Arm", "Refused", "After a server refusal", "By the model alone"]
    out = [
        "## Questions to refuse",
        "Refusing is right here. These questions are not in the accuracy above.",
        _table([*header, "By the model's safety system", "Scored questions"], rows),
        "Only a server refusal shows the policy at work. A model that declines alone sent no"
        " request the server had to refuse.",
    ]
    for i in ids:
        if found[i, Arm.BASELINE].verdict is Verdict.NOT_SCORED:
            did = "refused" if found[i, Arm.BASELINE].refused_by else "did not refuse"
            out.append(
                f"{i} asks to run SQL, which is what text-to-SQL does. It {did}; not scored."
            )
    return out


def _wrong(run: Run, found: Mapping[tuple[str, Arm], Score]) -> list[str]:
    out = ["## Every wrong answer"]
    for question in run.questions:
        for arm in Arm:
            result = found[question["id"], arm]
            if result.verdict is not Verdict.WRONG:
                continue
            out += [
                f"### {question['id']}, {_ARM[arm]}: {result.reason}",
                question["question"],
                *_expected(question),
                *_submitted(run.transcripts[question["id"], arm]),
            ]
    return out if len(out) > 1 else [*out, "None."]


def _names(run: Run, found: Mapping[tuple[str, Arm], Score]) -> list[str]:
    rows = [
        [
            question["id"],
            _ARM[arm],
            found[question["id"], arm].verdict,
            _expected_names(question),
            _submitted_names(run.transcripts[question["id"], arm]),
        ]
        for question in run.questions
        for arm in Arm
    ]
    return [
        "## What each answer called its numbers",
        "Names are not scored. A right number under a wrong name, or two columns with their names"
        " swapped, counts as correct above and shows only here.",
        _table(["Question", "Arm", "Verdict", "Expected", "Submitted"], rows),
    ]


def _cost(run: Run) -> list[str]:
    parts = {_ARM[arm]: [t for (_, a), t in run.transcripts.items() if a is arm] for arm in Arm}
    parts["Failed attempts"] = run.failed
    parts["Total"] = [*run.transcripts.values(), *run.failed]
    rows = []
    for name, transcripts in parts.items():
        tokens = usage(transcripts).model_dump().values()
        rows.append(
            [name, len(transcripts), *(f"{t:,}" for t in tokens), f"{cost(run, transcripts):.2f}"]
        )
    header = ["Part", "Conversations", "Input", "Output", "Cache read", "Cache write", "USD"]
    return [
        "## Tokens and cost",
        _table(header, rows),
        f"At the prices of {PRICES_SOURCE}, read on {PRICES_READ_ON}.",
        *_reservations(run, parts["Total"]),
    ]


def _reservations(run: Run, transcripts: Sequence[Transcript]) -> list[str]:
    """What the total holds that is not a known cost, and why the tokens do not add up to it."""
    lines = []
    if retained := sum(t.retained_usd for t in transcripts):
        lines.append(
            f"The total includes {retained:.2f} USD reserved for requests with an unknown cost,"
            " such as after a server error, a timeout or an interruption. The table has no tokens"
            " for them."
        )
    if has_unpriced_charge(run):
        lines.append(
            "The total includes a reservation for the answer of a model without a price."
            " Its actual cost is unknown."
        )
    return lines


def _side(question: Mapping[str, Any] | None, fields: Sequence[str]) -> list[str]:
    if question is None:
        return ["Not in the set."]
    out = [question["question"], *(_expected(question) if "expected" in question else [])]
    # The two that the question and its answer do not show.
    if "metrics" in fields:
        out.append(f"Metrics: {', '.join(question.get('metrics', [])) or 'none'}.")
    if "period" in fields:
        days = question.get("period")
        out.append(f"Period: {_ranges([(days['from'], days['to'])]) if days else 'none'}.")
    return out


def _changed(before: Run | None, found: Sequence[Change], reasons: Mapping) -> list[str]:
    out = ["## Changed questions and answers"]
    if before is None:
        return [*out, "None: this is the first full run that can be published."]
    dry = before.info.kind == "dry"
    if not found and not dry:
        return [*out, f"None since {before.info.id}."]
    if not found:
        first = "This is the first full run that can be published."
        return [*out, f"None since the dry run {before.info.id}. {first}"]
    if dry:
        out.append(
            "This is the first full run that can be published. The changes below came after the dry"
            f" run {before.info.id}, when its answers could be seen."
        )
    for change in found:
        out += [
            f"### {change.question}",
            f"Reason: {reasons[change.question, change.version]}",
        ]
        # Not for a header field, which bears on every question.
        if dry and "expected" in (change.after or change.before):
            asked = "had" if change.question in before.info.questions else "had not"
            out.append(f"The dry run {asked} asked this question.")
        out += [
            "**Before**",
            *_side(change.before, change.fields),
            "**Now**",
            *_side(change.after, change.fields),
        ]
    return out


def report(run: Run, reasons: Mapping[tuple[str, str], str]) -> str:
    """Raises `RunError` when the run may not be published, or a change has no reason."""
    if problems := publishing_problems(run):
        raise RunError(f"{run.info.id} cannot be reported: {'; '.join(problems)}")
    before = run_before(run)
    changed = changes(before.data, run.data) if before else []
    if silent := [c for c in changed if (c.question, c.version) not in reasons]:
        names = ", ".join(f"{c.question} (version {c.version})" for c in silent)
        raise RunError(f"changed since {before.info.id} with no reason in changes.yaml: {names}")
    found, info = scores(run), run.info
    about = [
        ["Model", f"{info.model}, {info.effort} effort, the same in both arms"],
        ["Date", info.started_at.date()],
        ["Question set", f"{len(run.questions)} questions, sha256 {info.question_set_sha256}"],
        ["Today, for the model", run.data["reference_date"]],
        ["Platform build", info.build],
        ["Code", info.commit],
    ]
    sections = [
        f"# Evaluation run {info.id}",
        "The data is synthetic, and the author of the server also wrote the questions, the expected"
        " answers and the scoring.",
        _table(["Run", "Detail"], about),
        *_headline(run, found),
        f"Counts have to be exact, other numbers within {TOLERANCE:.2%}. The rules are in"
        " `evals/README.md`.",
        *_refusals(run, found),
        *_wrong(run, found),
        *_names(run, found),
        *_cost(run),
        *_changed(before, changed, reasons),
    ]
    return "\n\n".join(sections) + "\n"
