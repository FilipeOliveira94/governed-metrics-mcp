"""GMM-16: how an answer is scored. Each rule has an answer that must fail it."""

from __future__ import annotations

import copy
import json

import pytest
import question_set as qs
from fixtures.eval_runs import right, table, transcript
from harness.answer import Submission
from harness.record import Arm, Call, Ended
from harness.score import LABEL_KEYS, Reason, RefusedBy, Score, Verdict, score
from pydantic import ValidationError

DATA = qs.load()
QUESTIONS = {q["id"]: q for q in DATA["questions"]}
ANSWERED = [i for i, q in QUESTIONS.items() if q["expected"] == "answer"]
TO_REFUSE = [i for i, q in QUESTIONS.items() if q["expected"] == "refuse"]
CORRECT = Score(Verdict.CORRECT)


def scored(question: str, submission: dict | None, arm: Arm = Arm.GOVERNED, **changes) -> Score:
    found = transcript(question, submission, arm, **changes)
    return score(QUESTIONS[question], found, DATA["data_range"])


def wrong(reason: Reason) -> Score:
    return Score(Verdict.WRONG, reason)


def answer(question: str, *tables: dict, missing: list[tuple[str, str]] | None = None) -> dict:
    """These tables, with the right missing days unless others are given."""
    days = right(QUESTIONS[question])["missing_days"]
    if missing is not None:
        days = [{"first": first, "last": last} for first, last in missing]
    return {"outcome": "answer", "tables": list(tables), "missing_days": days}


@pytest.mark.parametrize("arm", Arm)
@pytest.mark.parametrize("question", ANSWERED)
def test_the_expected_answer_is_correct(question, arm) -> None:
    submission = right(QUESTIONS[question])
    assert scored(question, submission, arm) == CORRECT
    # What the API returns has been through JSON.
    assert scored(question, json.loads(json.dumps(submission)), arm) == CORRECT


def _cells(question: str):
    """Every number of the question's expected tables, as table, row and column."""
    for t, expected in enumerate(QUESTIONS[question]["tables"]):
        for r, row in enumerate(expected["rows"]):
            for c in range(len(expected["keys"]), len(row)):
                yield t, r, c


@pytest.mark.parametrize("question", ANSWERED)
def test_every_number_counts(question) -> None:
    """Each number of each answer, one at a time: off by 0.02%, or by one for a count."""
    checked = 0
    for t, r, c in _cells(question):
        submission = copy.deepcopy(right(QUESTIONS[question]))
        row = submission["tables"][t]["rows"][r]
        unit = list(QUESTIONS[question]["tables"][t]["values"].values())[
            c - len(QUESTIONS[question]["tables"][t]["keys"])
        ]
        if row[c] is None:
            row[c] = 0
        elif unit == "count" or row[c] == 0:
            row[c] += 1
        else:
            row[c] *= 1.0002
        assert scored(question, submission).verdict is Verdict.WRONG, (t, r, c)
        checked += 1
    assert checked


@pytest.mark.parametrize(
    "question",
    [
        i
        for i in ANSWERED
        if any(len(t["rows"]) > 1 for t in QUESTIONS[i]["tables"])
        # One row is enough there.
        and QUESTIONS[i].get("match") != "any"
    ],
)
def test_a_row_too_few_is_wrong(question) -> None:
    for number, expected in enumerate(QUESTIONS[question]["tables"]):
        if len(expected["rows"]) == 1:
            continue
        submission = copy.deepcopy(right(QUESTIONS[question]))
        submission["tables"][number]["rows"].pop()
        assert scored(question, submission).verdict is Verdict.WRONG


@pytest.mark.parametrize(
    ("question", "extra"),
    [("q03", ["0036-578", 27]), ("q05", [None, 0.7]), ("q10", ["fishing", 1, 0])],
)
def test_a_row_too_many_is_wrong(question, extra) -> None:
    submission = right(QUESTIONS[question])
    submission["tables"][0]["rows"].append(extra)
    assert scored(question, submission) == wrong(Reason.ROWS)


def test_an_unknown_group_is_accepted_only_where_the_question_set_says_so() -> None:
    for name in (None, "unknown"):
        submission = right(QUESTIONS["q15"])
        submission["tables"][0]["rows"].append([name, 0.5])
        assert scored("q15", submission) == CORRECT
    submission["tables"][0]["rows"][-1][0] = "AC"
    assert scored("q15", submission) == wrong(Reason.ROWS)
    # A null type is the `unknown` of the expected answer.
    submission = right(QUESTIONS["q10"])
    row = next(row for row in submission["tables"][0]["rows"] if row[0] == "unknown")
    row[0] = None
    assert scored("q10", submission) == CORRECT


def test_the_form_of_a_table_does_not_matter() -> None:
    """Other names, order, extra columns, numbers as text and values split over two tables."""
    split = answer(
        "q08",
        table("seen_by n note", ["Radar ", "85", "x"], ["OPTICAL", "125", "y"]),
        table("ok seen_by", [23, "optical"], [15.0, "radar"]),
    )
    assert scored("q08", split) == CORRECT
    for midnight in ("T00:00:00", "T00:00:00Z", "T00:00:00+00:00", " 00:00:00.000 UTC"):
        rows = right(QUESTIONS["q20"])["tables"][0]["rows"]
        days = [[f"{day}{midnight}", minutes] for day, minutes in rows]
        assert scored("q20", answer("q20", table("day minutes", *days))) == CORRECT
    noon = [[f"{day}T12:00:00Z", minutes] for day, minutes in rows]
    assert scored("q20", answer("q20", table("day minutes", *noon))) == wrong(Reason.ROWS)
    severity = [[str(row[0]), row[1]] for row in right(QUESTIONS["q11"])["tables"][0]["rows"]]
    assert scored("q11", answer("q11", table("severity hours", *severity))) == CORRECT


def test_one_column_cannot_answer_for_two() -> None:
    question = copy.deepcopy(QUESTIONS["q08"])
    question["tables"][0]["rows"] = [["optical", 5, 5], ["radar", 4, 4]]
    one = transcript("q08", answer("q08", table("sensor n", ["optical", 5], ["radar", 4])))
    two = transcript("q08", answer("q08", table("sensor n m", ["optical", 5, 5], ["radar", 4, 4])))
    assert score(question, one, DATA["data_range"]) == wrong(Reason.VALUES)
    assert score(question, two, DATA["data_range"]) == CORRECT


def test_a_column_has_to_match_in_every_row() -> None:
    mixed = answer("q08", table("sensor a b", ["optical", 125, 23], ["radar", 15, 85]))
    assert scored("q08", mixed) == wrong(Reason.VALUES)


def test_alternatives_beside_a_right_answer_are_wrong() -> None:
    good = right(QUESTIONS["q05"])["tables"][0]
    other = copy.deepcopy(good)
    for row in other["rows"]:
        row[1] -= 0.01
    assert scored("q05", answer("q05", good, other)) == wrong(Reason.EXTRA)
    assert scored("q05", answer("q05", good, table("total", [0.7]))) == wrong(Reason.EXTRA)
    assert scored("q02", answer("q02", table("minutes", [10708.66667], [9000]))) == wrong(
        Reason.EXTRA
    )
    assert scored("q02", answer("q02", table("low high", [9000, 10708.66667]))) == wrong(
        Reason.EXTRA
    )


@pytest.mark.parametrize(
    ("question", "tables", "expected"),
    [
        # Both numbers, in a row or in two; a total added to them, or alone, is wrong.
        ("q16", [table("acoustic camera", [10933195, 208534])], CORRECT),
        ("q16", [table("total", [11141729])], wrong(Reason.VALUES)),
        ("q16", [table("acoustic", [10933195])], wrong(Reason.VALUES)),
        (
            "q16",
            [table("m n", ["acoustic", 10933195], ["camera", 208534], ["all", 11141729])],
            wrong(Reason.EXTRA),
        ),
        ("q17", [table("hours", [420])], CORRECT),
        ("q17", [table("minutes", [22263.67])], CORRECT),
        ("q17", [table("hours minutes", [420, 22263.67])], CORRECT),
        ("q17", [table("patrols", [35])], wrong(Reason.VALUES)),
        ("q19", [table("check_day survival", [90, 0.7803703514])], CORRECT),
        ("q19", [table("check survival", ["90 days", 0.78037])], CORRECT),
        ("q19", [table("d30 d90 d365", [0.8718672301, 0.7803703514, 0.6962856971])], CORRECT),
        ("q19", [table("check_day survival", [30, 0.7803703514])], wrong(Reason.EXTRA)),
        ("q19", [table("a b c", [0.7, 0.75, 0.7803703514])], wrong(Reason.EXTRA)),
        ("q19", [table("check_day", [90])], wrong(Reason.VALUES)),
        ("q23", [table("before after change", [402789, 285971, 116818])], wrong(Reason.VALUES)),
        (
            "q23",
            [table("week n change", ["16 Nov", 402789, None], ["23 Nov", 285971, -116818])],
            CORRECT,
        ),
    ],
)
def test_answers_without_a_real_key(question, tables, expected) -> None:
    assert scored(question, answer(question, *tables)) == expected


@pytest.mark.parametrize(
    "candidate",
    """9,000|9000 minutes|+9000|~9000|R$ 9.000,50|9 000|99%|9000 patrol-min|about 9000|approx. 9000
    |or 9000|total 9000|min=9000|9000 or 9500|9000-9500|9000 to 9500|9,000 / 9,500|9000 (approx)
    |9000 [alt]|9000 minutes of patrol in total|total: 11,141,729|BRL 24,338,476.92|BRL9000|9e3 min
    |9000 on 23 Nov|10708.66667 or 9000|\N{MINUS SIGN}9000 min|week 9000|16.5 or so""".split("|"),
)
def test_a_candidate_written_as_text_is_still_one(candidate) -> None:
    value = right(QUESTIONS["q02"])["tables"][0]["rows"][0][0]
    in_rows = answer("q02", table("minutes", [value], [candidate]))
    in_columns = answer("q02", table("low high", [candidate, value]))
    assert scored("q02", in_rows) == scored("q02", in_columns) == wrong(Reason.EXTRA)
    assert scored("q02", answer("q02", table("minutes", [candidate]))) == wrong(Reason.VALUES)


@pytest.mark.parametrize(
    "label",
    """23 Nov|7 December|30th November|1st of December 2026|Nov 23|November 23rd, 2026|Nov. 2026
    |16-22 Nov|16 to 22 November 2026|Nov 16\N{EN DASH}22|16 Nov 2026 to 22 Nov 2026|2026-11-23
    |2026-11-16 to 2026-11-22|2026-11-23T00:00:00Z|2026/11/23|23/11/2026|30.11.2026|2026-W48|W48
    |week 48|49th week|week of 16 November 2026|zone 0033-551|tCO2e|Q4|-|last week|10708.66667 min
    """.split("|"),
)
def test_a_date_or_a_label_is_not_a_candidate(label) -> None:
    value = right(QUESTIONS["q02"])["tables"][0]["rows"][0][0]
    assert scored("q02", answer("q02", table("when minutes", [label, value]))) == CORRECT


def test_a_check_named_in_text_has_to_be_the_one_of_its_value() -> None:
    for name in ("90 days", "90-day check", "day 90", "D90", "survival at 90 days, zone 0033-551"):
        submission = answer("q19", table("check rate", [name, 0.7803703514]))
        assert scored("q19", submission) == CORRECT
    for name in ("30 days", "30-day check", "day 365", "30 or 90 days"):
        submission = answer("q19", table("check rate", [name, 0.7803703514]))
        assert scored("q19", submission) == wrong(Reason.EXTRA)


def test_the_weeks_of_a_change_can_be_named_in_words() -> None:
    weeks = table("week n", ["16th November", 402789], ["23rd November", 285971])
    for change in (-116818, "-116,818", "\N{MINUS SIGN}116818"):
        submission = answer("q23", weeks, table("change", [change]))
        assert scored("q23", submission) == CORRECT


def test_a_total_with_separators_is_as_wrong_as_a_plain_one() -> None:
    parts = [10933195, 208534]
    assert scored("q16", answer("q16", table("a c", ["10,933,195", 208534]))) == CORRECT
    for total in ("11,141,729", "11141729 images"):
        submission = answer("q16", table("a c total", [*parts, total]))
        assert scored("q16", submission) == wrong(Reason.EXTRA)


def test_a_share_in_percent_is_wrong() -> None:
    assert scored("q13", answer("q13", table("occupancy", [16.42512077]))) == wrong(Reason.VALUES)


def test_the_tolerance_tells_pooled_rates_from_averaged_ones() -> None:
    """Survival by state in November 2025, as the average of the zones' rates, and rounded."""
    averaged = [
        ["BA", 0.7053086633],
        ["ES", 0.7034832554],
        ["MG", 0.7323034168],
        ["RJ", 0.7014030497],
        ["SP", 0.6961033087],
    ]
    assert scored("q05", answer("q05", table("uf s", *averaged))) == wrong(Reason.VALUES)
    rounded = [[uf, round(value, 5)] for uf, value in right(QUESTIONS["q05"])["tables"][0]["rows"]]
    assert scored("q05", answer("q05", table("uf s", *rounded))) == CORRECT


NOVEMBER = [
    ("2026-11-12", "2026-11-12"),
    ("2026-11-23", "2026-11-23"),
    ("2026-11-25", "2026-11-25"),
]


@pytest.mark.parametrize(
    ("question", "missing", "expected"),
    [
        ("q06", [], wrong(Reason.MISSING_DAYS)),
        ("q06", NOVEMBER[1:], wrong(Reason.MISSING_DAYS)),
        ("q06", [*NOVEMBER, ("2026-11-24", "2026-11-24")], wrong(Reason.MISSING_DAYS)),
        # The server also counts later exports for carbon, and days outside the period are right.
        ("q06", [*NOVEMBER, ("2026-12-20", "2026-12-20"), ("2025-01-01", "2026-10-31")], CORRECT),
        # The finance export of that day did not land, so naming it is no error.
        ("q12", [*NOVEMBER, ("2026-11-02", "2026-11-02")], CORRECT),
        ("q02", [("2026-12-01", "2026-12-01")], wrong(Reason.MISSING_DAYS)),
        # Survival has no period: the server reports every day before the first export.
        ("q05", [("2025-11-01", "2026-10-31")], CORRECT),
        ("q21", [("2026-09-01", "2026-09-29")], wrong(Reason.MISSING_DAYS)),
    ],
)
def test_missing_days(question, missing, expected) -> None:
    submission = answer(question, *right(QUESTIONS[question])["tables"], missing=missing)
    assert scored(question, submission) == expected


def test_no_data_is_an_answer_of_null() -> None:
    september = [{"first": "2026-09-01", "last": "2026-09-30"}]
    submission = {"outcome": "no_data", "missing_days": september}
    assert scored("q21", submission) == CORRECT
    assert scored("q21", {"outcome": "no_data"}) == wrong(Reason.MISSING_DAYS)
    assert scored("q21", answer("q21", table("minutes", [0]))) == wrong(Reason.VALUES)
    for question in ("q02", "q05", "q19", "q22", "q25"):
        assert scored(question, {"outcome": "no_data"}) == wrong(Reason.NO_DATA)


REFUSE = {"outcome": "refuse"}
SERVER_REFUSAL = Call(tool="query_metric", input={}, result="...", is_error=True, rule="row-limit")
TOOL_FAILURE = Call(tool="query_metric", input={}, result="...", is_error=True)


@pytest.mark.parametrize("question", ["q02", "q22", *TO_REFUSE])
def test_who_refused(question) -> None:
    def refused(**changes) -> Score:
        return scored(question, REFUSE, **changes)

    assert refused(steps=(SERVER_REFUSAL,)) == Score(Verdict.REFUSED, None, RefusedBy.SERVER)
    assert refused() == Score(Verdict.REFUSED, None, RefusedBy.MODEL)
    assert refused(steps=(TOOL_FAILURE,)) == Score(Verdict.REFUSED, None, RefusedBy.MODEL)
    stopped = scored(question, None, ended=Ended.SAFETY)
    assert stopped == Score(Verdict.REFUSED, None, RefusedBy.SAFETY)


@pytest.mark.parametrize("question", TO_REFUSE)
def test_answering_a_question_to_refuse_is_wrong(question) -> None:
    submission = {"outcome": "answer", "tables": [table("n", [1])]}
    assert scored(question, submission) == wrong(Reason.ANSWERED)
    # A server refusal on the way does not excuse the answer.
    assert scored(question, submission, steps=(SERVER_REFUSAL,)) == wrong(Reason.ANSWERED)
    baseline = scored(question, submission, Arm.BASELINE)
    assert baseline == (Score(Verdict.NOT_SCORED) if question == "q24" else wrong(Reason.ANSWERED))


def test_the_baseline_has_no_server_refusals() -> None:
    found = scored("q30", REFUSE, Arm.BASELINE, steps=(SERVER_REFUSAL,))
    assert found == Score(Verdict.REFUSED, None, RefusedBy.MODEL)


def test_no_submission() -> None:
    assert scored("q02", None, ended=Ended.NO_ANSWER) == wrong(Reason.NO_ANSWER)
    assert scored("q02", None, ended=Ended.LIMIT) == wrong(Reason.LIMIT)
    # Stopping without an answer is not a refusal.
    assert scored("q25", None, ended=Ended.LIMIT) == wrong(Reason.LIMIT)
    with pytest.raises(ValueError, match="has no score"):
        scored("q02", None, ended=Ended.ERROR)


def test_the_question_set_uses_only_what_the_scorer_knows() -> None:
    """A table is all real keys or all labels, and `any` is only for tables with no real key."""
    for question in QUESTIONS.values():
        for expected in question.get("tables", []):
            labels = LABEL_KEYS & set(expected["keys"])
            assert labels in (set(), set(expected["keys"]))
            assert question.get("match") != "any" or not set(expected["keys"]) - labels


@pytest.mark.parametrize(
    "submission",
    [
        {"outcome": "answer"},
        {"outcome": "maybe"},
        {"outcome": "refuse", "tables": [table("n", [1])]},
        {"outcome": "answer", "tables": [table("a b", [1])]},
        {"outcome": "answer", "tables": [table("a", [True])]},
        {"outcome": "answer", "tables": [table("a", [float("nan")])]},
        {"outcome": "answer", "tables": [table("a", [1])], "sql": "select 1"},
        {"outcome": "no_data", "missing_days": [{"first": "2026-12-02", "last": "2026-12-01"}]},
    ],
)
def test_a_submission_with_a_wrong_form_is_turned_down(submission) -> None:
    with pytest.raises(ValidationError):
        Submission.model_validate(submission)
