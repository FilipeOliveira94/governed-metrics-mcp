"""GMM-5 P3: MetricFlow's SQL on the DuckDB fixture gives the values worked out by hand.

Each expected value is computed from the rows in `fixtures/gold_duckdb.py`, not from a
MetricFlow run. Rows outside 2026-11-30..2026-12-13 must not count.
"""

from __future__ import annotations

import datetime as dt

import pytest
from fixtures.gold_duckdb import build
from fixtures.proof import (
    END,
    MANIFEST_PATH,
    PROOF_QUERIES,
    START,
    assert_rows_match,
    fetch_rows,
    reference_sql,
)

from governed_metrics_mcp.semantic.engine import Dialect, MetricCompiler

W1 = dt.datetime(2026, 11, 30)
W2 = dt.datetime(2026, 12, 7)

EXPECTED = {
    # Z1 30 + Z2 15.5 at 08:00; Z3 60 at 09:00; unknown 5 on 12-02; Z3 7 on the last
    # day at 05:00. 11-29 and 12-14 are out.
    "sum_by_hour": [
        (dt.datetime(2026, 12, 1, 8), 45.5),
        (dt.datetime(2026, 12, 1, 9), 60.0),
        (dt.datetime(2026, 12, 2, 10), 5.0),
        (dt.datetime(2026, 12, 13, 5), 7.0),
    ],
    # Sum of detected over sum of active days, per week and species; 0/0 is NULL.
    "ratio_by_week_species": [
        (W1, "sp1", (2 + 1) / (7 + 7)),
        (W1, "sp2", (0 + 3) / (7 + 7)),
        (W2, "sp1", (7 + 0) / (7 + 0)),
        (W2, "sp2", (1 + 0) / (7 + 0)),
        (W2, "sp3", None),
    ],
    # Mean of the zone-method weekly values; the NULL index does not count.
    "average_by_week": [
        (W1, (1.2 + 0.8 + 2.0) / 3),
        (W2, (1.5 + 0.9) / 2),
    ],
    # Latest month per zone in the period (months Nov and Dec): Z1 Dec 110, Z2 Nov 50,
    # Z3 Dec 70. Z1 Oct and Z3 Jan are out of the period.
    "semi_additive_period": [(110.0 + 50.0 + 70.0,)],
    # R-A = Z1 + Z2; R-B = Z3; zone `unknown` has no reserve.
    "sum_by_hour_reserve": [
        (dt.datetime(2026, 12, 1, 8), "R-A", 45.5),
        (dt.datetime(2026, 12, 1, 9), "R-B", 60.0),
        (dt.datetime(2026, 12, 2, 10), None, 5.0),
        (dt.datetime(2026, 12, 13, 5), "R-B", 7.0),
    ],
}


def _close(actual: tuple, expected: tuple) -> bool:
    if len(actual) != len(expected):
        return False
    for a, e in zip(actual, expected, strict=True):
        if isinstance(e, float):
            if a is None or abs(a - e) > 1e-12:
                return False
        elif a != e:
            return False
    return True


@pytest.fixture(scope="module")
def run():
    compiler = MetricCompiler(MANIFEST_PATH.read_text())
    conn = build()

    def _run(query):
        sql = compiler.compile_sql(query.metrics, query.group_by, START, END, Dialect.DUCKDB)
        return conn.execute(sql).fetchall()

    yield _run
    conn.close()


def test_every_proof_query_has_an_expected_value() -> None:
    assert {q.key for q in PROOF_QUERIES} == set(EXPECTED)


@pytest.mark.parametrize("query", PROOF_QUERIES, ids=lambda q: q.key)
def test_reference_sql_agrees_on_the_fixture(query) -> None:
    """P4's reference SQL gives the hand-computed values too, so a P4 failure is MetricFlow's."""
    conn = build()
    try:
        rows = fetch_rows(conn.cursor(), reference_sql(START, END)[query.key])
    finally:
        conn.close()
    expected = sorted(EXPECTED[query.key], key=lambda r: tuple((v is None, v) for v in r))
    assert_rows_match(query.key, rows, expected)


@pytest.mark.parametrize("query", PROOF_QUERIES, ids=lambda q: q.key)
def test_duckdb_results_equal_hand_computed_values(run, query) -> None:
    actual = run(query)
    expected = EXPECTED[query.key]
    assert len(actual) == len(expected), actual
    for a, e in zip(actual, expected, strict=True):
        assert _close(a, e), (a, e)
