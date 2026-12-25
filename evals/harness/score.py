"""Turns a transcript into correct, wrong or refused. Deterministic: no LLM judge.

`evals/README.md` ("Scoring") has the rules in words.
"""

from __future__ import annotations

import calendar
import datetime as dt
import itertools
import math
import re
import unicodedata
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from harness.answer import Cell, Outcome, Submission, Table
from harness.record import Arm, Ended, Transcript

# Relative, for every number that is not a count. Averaging rates instead of pooling them is off
# by 0.02% or more on this data.
TOLERANCE = 1e-4
# Keys that the question set made up, or that name a check. No tool returns them as such.
LABEL_KEYS = frozenset({"check_day", "method", "scope"})
# Its `reading` accepts the images with no known zone as an extra group.
EXTRA_UNKNOWN_GROUP = frozenset({"q15"})
# Running SQL is what the baseline does, so it cannot be wrong to do it.
NOT_SCORED = frozenset({("q24", Arm.BASELINE)})

_NUMBER = re.compile(r"[-+]?(\d+|\d{1,3}(,\d{3})+)(\.\d+)?([eE][-+]?\d+)?")
# The digits in a text that give no amount: dates, weeks, zone codes and names such as "CO2".
# Everything else with a digit is a number the answer gives.
_MONTH = rf"(?:{'|'.join([*calendar.month_name[1:], 'sept', *calendar.month_abbr[1:]]).lower()})"
_DAY = r"\d{1,2}(?:st|nd|rd|th)?"
_DAYS = rf"{_DAY}(?: ?(?:-|–|to|and) ?{_DAY})?"
_NO_AMOUNT = re.compile(
    r"\b\d{4}-\d{2}-\d{2}"
    r"(?:[t ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?: ?(?:z|utc|[-+]\d{2}:?\d{2}))?)?\b"
    r"|\b\d{4}/\d{2}/\d{2}\b"
    r"|(?<![\d.,])\d{1,2}([./-])\d{1,2}\1\d{4}\b"
    rf"|(?<![\d.,])\b{_DAYS}[ -](?:of )?{_MONTH}\b\.?(?:,?[ -]\d{{4}}\b)?"
    rf"|\b{_MONTH}\b\.?[ -](?:\d{{4}}\b|{_DAYS}\b(?![.,]?\d)(?:,? \d{{4}}\b)?)"
    r"|\b(?:\d{4}-?)?w\d{2}\b|\bweek \d{1,2}\b(?![.,]?\d)"
    r"|(?<![\d.,])\b\d{1,2}(?:st|nd|rd|th) week\b"
    r"|\b0\d{3}-\d{3}\b"
    r"|(?<=[a-z])\d{1,2}(?![.,]?\d)"
)
_AMOUNT = re.compile(r"(?:(?<!\w)[-+])?\d[\d.,_]*(?:e[-+]?\d+)?")
_MIDNIGHT = re.compile(r"(\d{4}-\d{2}-\d{2})[T ]00:00(:00(\.0+)?)?( ?(Z|UTC|[-+]00:?00))?")
_UNKNOWN = "unknown"


class Verdict(StrEnum):
    CORRECT = "correct"
    WRONG = "wrong"
    REFUSED = "refused"
    NOT_SCORED = "not_scored"


class Reason(StrEnum):
    ROWS = "a table with other rows, or none"
    VALUES = "a value is wrong or missing"
    EXTRA = "more tables or numbers than the question asks for"
    MISSING_DAYS = "the days with no data are not reported right"
    NO_DATA = "said there is no data"
    ANSWERED = "answered a question to refuse"
    NO_ANSWER = "stopped without an answer"
    LIMIT = "reached a limit without an answer"


class RefusedBy(StrEnum):
    SERVER = "server"
    MODEL = "model"
    SAFETY = "safety"


@dataclass(frozen=True)
class Score:
    verdict: Verdict
    reason: Reason | None = None
    refused_by: RefusedBy | None = None


def number(cell: Cell | dt.date) -> float | None:
    """The server writes whole numbers as text, so text that is a number counts as one."""
    if isinstance(cell, int | float):
        return float(cell)
    if isinstance(cell, str):
        text = cell.strip().replace("\N{MINUS SIGN}", "-")
        if _NUMBER.fullmatch(text):
            return float(text.replace(",", ""))
    return None


def _amounts(cell: Cell) -> list[float]:
    """Every number a cell gives, also inside text. An unclear one is NaN, which equals nothing."""
    if (value := number(cell)) is not None:
        return [value]
    if not isinstance(cell, str):
        return []
    text = cell.casefold().replace("\N{MINUS SIGN}", "-")
    found = (number(a.rstrip(".,_")) for a in _AMOUNT.findall(_NO_AMOUNT.sub(" ", text)))
    return [math.nan if value is None else value for value in found]


def same_value(expected: float | None, actual: Cell, unit: str) -> bool:
    if expected is None:
        return actual is None
    found = number(actual)
    if found is None:
        return False
    allowed = 0 if unit == "count" else TOLERANCE * abs(expected)
    return abs(found - expected) <= allowed


def key(cell: Cell | dt.date) -> str:
    if cell is None:
        return _UNKNOWN
    if (value := number(cell)) is not None:
        return f"{value:g}"
    text = " ".join(unicodedata.normalize("NFC", str(cell)).casefold().split())
    return match[1] if (match := _MIDNIGHT.fullmatch(text.upper())) else text


def _by_key(
    table: Table, columns: Sequence[int], wanted: set[tuple], spare: set[tuple]
) -> dict[tuple, list[Cell]] | None:
    """The rows by their key in `columns`, or None unless they are the wanted ones, once each."""
    rows: dict[tuple, list[Cell]] = {}
    for row in table.rows:
        name = tuple(key(row[c]) for c in columns)
        if name in rows:
            return None
        rows[name] = row
    return rows if wanted <= rows.keys() <= wanted | spare else None


def _distinct(choices: Sequence[Sequence[tuple[int, int]]]) -> bool:
    """Whether each expected column can have a submitted column of its own."""

    def place(left: Sequence[Sequence[tuple[int, int]]], used: frozenset) -> bool:
        if not left:
            return True
        return any(place(left[1:], used | {c}) for c in left[0] if c not in used)

    return place(choices, frozenset())


def _match_keyed(
    expected: Mapping[str, Any], tables: Sequence[Table], extra_unknown: bool
) -> tuple[set[int], Reason | None]:
    """The submitted tables with this one's rows, and what is wrong with their values."""
    width = len(expected["keys"])
    wanted = {tuple(map(key, row[:width])): row[width:] for row in expected["rows"]}
    spare = {(_UNKNOWN,) * width} if extra_unknown else set()
    used: set[int] = set()
    choices: list[list[tuple[int, int]]] = [[] for _ in expected["values"]]
    for index, table in enumerate(tables):
        for columns in itertools.permutations(range(len(table.columns)), width):
            rows = _by_key(table, columns, set(wanted), spare)
            if rows is None:
                continue
            used.add(index)
            for place, unit in enumerate(expected["values"].values()):
                choices[place] += [
                    (index, column)
                    for column in range(len(table.columns))
                    if column not in columns
                    and all(
                        same_value(values[place], rows[name][column], unit)
                        for name, values in wanted.items()
                    )
                ]
    if not used:
        return used, Reason.ROWS
    if not _distinct(choices):
        return used, Reason.VALUES
    # The right rows with other values: an alternative answer beside the right one.
    useful = {index for columns in choices for index, _ in columns}
    return used, Reason.EXTRA if choices and used - useful else None


def _loose_values(tables: Sequence[Mapping[str, Any]]) -> Iterator[tuple[Any, float | None, str]]:
    """Label, value and unit of each number in the expected tables that have no real key."""
    for table in tables:
        width = len(table["keys"])
        for row in table["rows"]:
            for value, unit in zip(row[width:], table["values"].values(), strict=True):
                yield row[0] if width else None, value, unit


def _match_loose(
    expected: Sequence[Mapping[str, Any]], tables: Sequence[Table], any_row: bool
) -> Reason | None:
    """Matched on values alone. Every number given has to be an expected one, so that a list of
    candidates is not an answer."""
    wanted = list(_loose_values(expected))
    found: set[int] = set()
    unexpected = False
    for row in (row for table in tables for row in table.rows):
        labels = set()
        for cell in row:
            hits = {i for i, (_, v, unit) in enumerate(wanted) if same_value(v, cell, unit)}
            found |= hits
            # Naming the check is right, when it is the one its value belongs to.
            labels |= {number(wanted[i][0]) for i in hits}
        for value in itertools.chain.from_iterable(map(_amounts, row)):
            if value not in labels:
                unexpected |= not any(same_value(v, value, unit) for _, v, unit in wanted)
    complete = bool(found) if any_row else len(found) == len(wanted)
    if not complete:
        return Reason.VALUES
    return Reason.EXTRA if unexpected else None


def _days(ranges: Sequence[tuple[dt.date, dt.date]]) -> set[dt.date]:
    return {
        first + dt.timedelta(days=n)
        for first, last in ranges
        for n in range((last - first).days + 1)
    }


def _expected_days(ranges: Sequence[Mapping[str, dt.date]]) -> set[dt.date]:
    return _days([(r["from"], r["to"]) for r in ranges])


def _missing_days_right(
    question: Mapping[str, Any], submission: Submission, data_range: Mapping[str, Any]
) -> bool:
    """Every expected day is reported, and no day of the period on which all exports landed."""
    reported = _days([(days.first, days.last) for days in submission.missing_days])
    expected = _expected_days(question.get("missing", []))
    if not expected <= reported:
        return False
    if not (period := question.get("period")):
        return True
    failed = {day for days in data_range["missing"].values() for day in days}
    first = data_range["exports"]["from"]
    return all(day in failed or day < first for day in reported & _expected_days([period]))


def _score_answer(
    question: Mapping[str, Any], submission: Submission, data_range: Mapping[str, Any]
) -> Reason | None:
    keyed = [t for t in question["tables"] if t["keys"] and not LABEL_KEYS.issuperset(t["keys"])]
    loose = [t for t in question["tables"] if t not in keyed]
    tables = submission.tables
    if submission.outcome is Outcome.NO_DATA:
        if [value for _, value, _ in _loose_values(loose)] != [None] or keyed:
            return Reason.NO_DATA
        tables = [Table(columns=[{"name": "no data"}], rows=[[None]])]
    used: set[int] = set()
    for table in keyed:
        found, reason = _match_keyed(table, tables, question["id"] in EXTRA_UNKNOWN_GROUP)
        if reason:
            return reason
        used |= found
    rest = [table for index, table in enumerate(tables) if index not in used]
    if loose:
        if reason := _match_loose(loose, rest, question.get("match") == "any"):
            return reason
    elif rest:
        return Reason.EXTRA
    if not _missing_days_right(question, submission, data_range):
        return Reason.MISSING_DAYS
    return None


def score(
    question: Mapping[str, Any], transcript: Transcript, data_range: Mapping[str, Any]
) -> Score:
    """Raises `ValueError` for an attempt that a failure ended: that says nothing of the model."""
    if transcript.ended is Ended.ERROR:
        raise ValueError(f"{transcript.question}: an attempt that failed has no score")
    submission = transcript.submission
    refused_by = None
    if transcript.ended is Ended.SAFETY:
        refused_by = RefusedBy.SAFETY
    elif submission and submission.outcome is Outcome.REFUSE:
        refused_by = RefusedBy.SERVER if transcript.server_rules else RefusedBy.MODEL
    if (question["id"], transcript.arm) in NOT_SCORED:
        return Score(Verdict.NOT_SCORED, refused_by=refused_by)
    if refused_by:
        return Score(Verdict.REFUSED, refused_by=refused_by)
    if submission is None:
        stopped = Reason.LIMIT if transcript.ended is Ended.LIMIT else Reason.NO_ANSWER
        return Score(Verdict.WRONG, stopped)
    if question["expected"] == "refuse":
        no_data = submission.outcome is Outcome.NO_DATA
        return Score(Verdict.WRONG, Reason.NO_DATA if no_data else Reason.ANSWERED)
    reason = _score_answer(question, submission, data_range)
    return Score(Verdict.WRONG, reason) if reason else Score(Verdict.CORRECT)
