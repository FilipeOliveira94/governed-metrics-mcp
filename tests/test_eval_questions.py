"""GMM-15: the evaluation question set keeps its shape and the hard rules.

Every check has a planted bad case that must fail it, so a check that stops looking fails here.
The numbers themselves are compared with Trino by `evals/check_answers.py check`, by hand.
"""

from __future__ import annotations

import copy
import datetime as dt
import json
import pathlib
from decimal import Decimal

import check_answers
import pytest
import question_set as qs

MANIFEST = pathlib.Path(__file__).parent / "fixtures" / "semantic_manifest.json"
METRICS = {metric["name"] for metric in json.loads(MANIFEST.read_text())["metrics"]}
PATROLS = "iceberg_readonly.bioguardia_operations.mart_bioguardia_patrol_coverage"


@pytest.fixture
def data() -> dict:
    return copy.deepcopy(qs.load())


def problems(data: dict, sql: dict[str, str] | None = None) -> str:
    return "\n".join(qs.validate(data, qs.load_sql() if sql is None else sql, METRICS))


def test_the_committed_set_has_no_problem(data) -> None:
    assert problems(data) == ""


def _set(path: list, value):
    def change(data: dict) -> None:
        target = data
        for step in path[:-1]:
            target = target[step]
        target[path[-1]] = value

    return change


TABLE = ["questions", 1, "tables", 0]
REFUSAL = ["questions", 23]
AMBIGUOUS = ["questions", 15]
GAP = ["questions", 19]
NOT_A_GAP = {"from": dt.date(2026, 12, 1), "to": dt.date(2026, 12, 1)}


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (lambda d: d["questions"].pop(), "ids are not q01 to q30"),
        (_set(["questions", 1, "id"], "q01"), "ids are not q01 to q30"),
        (_set(["questions", 1, "category"], "ambiguous"), "categories are not"),
        (_set(["questions", 0, "question"], "Where did coverage fall?"), "demo question"),
        (_set(["reference_date"], None), "no reference_date"),
        (_set(["data_range"], None), "no data_range"),
        (_set(["build", "invocation_id"], ""), "no build.invocation_id"),
        (_set(["build", "snapshots"], {}), "no build.snapshots"),
        (_set(["review"], {"reviewed_by": "Filipe", "reviewed_on": None}), "header: review"),
        (_set([*TABLE, "sql"], "q99"), "no SQL file q99.sql"),
        (_set([*TABLE, "rows"], []), "needs columns and rows"),
        (_set([*TABLE, "rows"], [[1, 2, 3, 4, 5]]), "does not match the columns"),
        (_set([*TABLE, "rows"], [["Maria Silva, CPF 000"]]), "not a number or null"),
        (_set([*TABLE, "values"], {"patrol_minutes": None}), "no known unit"),
        (_set([*TABLE, "values"], {"offender_count": "count"}), "looks like personal data"),
        (_set([*TABLE, "values"], {"staff_name": "count"}), "looks like personal data"),
        (_set([*TABLE, "keys"], ["patrol_id"]), "not an allowed dimension"),
        (_set([*TABLE, "keys"], ["notes"]), "not an allowed dimension"),
        (_set(["questions", 1, "metrics"], ["bioguardia_patrols"]), "not a metric of the build"),
        (_set(["questions", 1, "reading"], ""), "how the question is read"),
        (_set([*AMBIGUOUS, "match"], None), "`all` or `any`"),
        (_set([*GAP, "missing"], []), "lists the missing dates"),
        (_set(["questions", 11, "missing"], []), "q12: missing is wrong for 2026-11-12"),
        (_set(["questions", 1, "missing"], [NOT_A_GAP]), "q02: missing is wrong for 2026-12-01"),
        (_set(["questions", 21, "metrics"], ["bioguardia_incidents"]), "wrong for 2026-11-02"),
        (_set(["questions", 1, "period"], None), "q02: names no period"),
        (_set(["questions", 3, "period"], NOT_A_GAP), "q04: survival is by planting month"),
        (_set(["build", "snapshots", "silver.patrols"], "1"), "snapshot of silver.patrols"),
        (_set([*REFUSAL, "rule"], 7), "names rule 1 to 4"),
        (_set([*REFUSAL, "expected"], "answer"), "names rule 1 to 4"),
        (_set([*REFUSAL, "metrics"], ["bioguardia_incidents"]), "no metrics and no answer"),
    ],
)
def test_a_bad_set_is_caught(data, change, problem) -> None:
    change(data)
    assert problem in problems(data)


def test_duplicate_rows_and_unused_sql_are_caught(data) -> None:
    table = data["questions"][2]["tables"][0]
    table["rows"].append(table["rows"][0])
    found = problems(data, qs.load_sql() | {"q99": f"select 1 from {PATROLS}"})
    assert "two rows have the same key" in found
    assert "q99.sql: used by no question" in found


@pytest.mark.parametrize(
    ("sql", "problem"),
    [
        ("select 1 from iceberg_readonly.silver.patrols", "reads iceberg_readonly.silver.patrols"),
        (f"select 1 from {PATROLS.replace('_readonly', '')}", "reads iceberg.bioguardia"),
        ("select 1 from iceberg_readonly.marketplace.mart_orders", "reads iceberg_readonly.market"),
        (
            "select 1 from iceberg_readonly.bioguardia_reconciliation.mart_bioguardia_x",
            "reads iceberg_readonly.bioguardia_reconciliation",
        ),
        ('select 1 from "iceberg_readonly"."silver"."x"', "reads iceberg_readonly.silver.x"),
        (f"select 1 from {PATROLS} p, silver.patrols", "reads silver.patrols"),
        (f"select 1 from {PATROLS} a join {PATROLS} b on true, silver.patrols", "reads silver"),
        (f"select 1 from (select 1 from {PATROLS}) t, silver.patrols", "reads silver.patrols"),
        (f"select (select count(*) from silver.patrols) from {PATROLS}", "reads silver.patrols"),
        (f"select 1 from {PATROLS} union all select 1 from (silver.patrols)", "reads silver"),
        (f"select '--' from {PATROLS} union all select 1 from silver.patrols", "reads silver"),
        (f"with a as (select 1 from silver.patrols) select 1 from a, {PATROLS}", "reads silver"),
        (
            'with "silver.patrols" as (select 1) select 1 from silver.patrols'
            f" union all select 1 from {PATROLS}",
            "reads silver.patrols",
        ),
        (f"select 1 from {PATROLS} union all table silver.patrols", ""),
        (f"select 1 from {PATROLS}; select 2", "not one SELECT"),
        (f"delete from {PATROLS}", "not one SELECT"),
        ("with a as (select 1) select * from a", "reads no BioGuardia Gold relation"),
        (f"-- password: hunter2\nselect 1 from {PATROLS}", "names a secret"),
    ],
)
def test_bad_sql_is_caught(sql, problem) -> None:
    found = qs.sql_problems(sql)
    assert found
    assert problem in "\n".join(found)


def test_good_sql_passes() -> None:
    sql = f"-- note\nwith a as (select 1 from {PATROLS}) select 1 from a join {PATROLS} b on true"
    assert qs.sql_problems(sql) == []


def test_no_secret_in_the_eval_files() -> None:
    for path in [qs.QUESTIONS_PATH, *qs.SQL_DIR.glob("*.sql")]:
        assert not qs.SECRET.search(path.read_text()), path


@pytest.mark.parametrize(
    ("expected", "actual", "equal"),
    [
        (0.7838631899, 0.78386318991234, True),
        (0.7838, 0.78386318991234, False),
        (4760214.36, Decimal("4760214.36"), True),
        (4760214.36, Decimal("4760214.37"), False),
        (104, 104, True),
        (104, 105, False),
        (None, None, True),
        (None, 0.0, False),
        (0.0, None, False),
        (dt.date(2026, 10, 12), dt.date(2026, 10, 12), True),
    ],
)
def test_answers_are_compared_to_the_stated_precision(expected, actual, equal) -> None:
    assert check_answers.same(expected, actual) is equal


def test_a_changed_result_is_reported(data) -> None:
    table = data["questions"][7]["tables"][0]
    columns = ["sensor", "alerts", "confirmed_alerts"]
    good = [["optical", 104, 39], ["radar", 49, 16]]
    table["rows"] = good
    assert check_answers.table_differences(table, columns, good) == []
    assert check_answers.table_differences(table, columns, [good[0], ["radar", 49, 17]])
    assert check_answers.table_differences(table, columns, good[:1])
    table["rows"] = [row[:2] for row in good]
    assert check_answers.table_differences(table, columns, good)
    table["rows"] = good
    assert check_answers.table_differences(table, ["sensor", "x", "y"], good)


def test_nothing_runs_when_a_sql_file_reads_outside_gold(monkeypatch, capsys) -> None:
    monkeypatch.setattr(qs, "load_sql", lambda: {"q02": "select 1 from silver.patrols"})
    monkeypatch.setattr(check_answers, "run", lambda sql: pytest.fail("ran the SQL"))
    assert [check_answers.main(mode) for mode in ("print", "check")] == [1, 1]
    assert "reads silver.patrols" in capsys.readouterr().out


def test_nothing_runs_when_a_snapshot_is_outside_gold(data, monkeypatch) -> None:
    monkeypatch.setattr(check_answers, "run", lambda sql: pytest.fail("ran the SQL"))
    data["build"]["snapshots"]["silver.patrols"] = "1"
    assert "silver.patrols" in check_answers.check(data, qs.load_sql())[0]


def test_the_review_sheet_shows_every_question_once(data) -> None:
    sheet = check_answers.review(data, qs.load_sql())
    assert [sheet.count(f"### {q['id']} ") for q in data["questions"]] == [1] * 30
    assert all(q["question"] in sheet for q in data["questions"])
