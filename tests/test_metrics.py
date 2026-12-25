"""GMM-13: every served metric equals hand-written SQL, at every grain and by every dimension.

It runs on the DuckDB fixture; `integration/test_metrics_trino.py` makes the same comparison on the
real Gold.
"""

from __future__ import annotations

import datetime as dt

import pytest
from fixtures.gold_duckdb import build
from fixtures.query import answer, answers, duckdb_context, fixture_catalog
from fixtures.reference import (
    REFERENCES,
    answer_rows,
    reference_rows,
    reference_sql,
    same,
)

from governed_metrics_mcp.policy.allowlist import ARRIVAL, Arrival, Dimension, Grain, Metric

# Whole periods, around the rows of `fixtures/gold_duckdb.py`.
RANGES = {
    Grain.HOUR: (dt.date(2026, 11, 30), dt.date(2026, 12, 13)),
    Grain.DAY: (dt.date(2026, 11, 1), dt.date(2026, 12, 13)),
    Grain.WEEK: (dt.date(2026, 11, 30), dt.date(2026, 12, 13)),
    Grain.MONTH: (dt.date(2025, 10, 1), dt.date(2026, 12, 31)),
    Grain.QUARTER: (dt.date(2025, 10, 1), dt.date(2026, 12, 31)),
    Grain.YEAR: (dt.date(2025, 1, 1), dt.date(2026, 12, 31)),
    # From a Monday that opens a month to a Sunday that ends one: whole for every metric.
    Grain.WHOLE_RANGE: (dt.date(2025, 9, 1), dt.date(2027, 1, 31)),
}
# Not in the list: survival at 365 days, which the fixture has for one planting month only.
NOT_ADDITIVE = [
    Metric.DAYS_TO_VALIDATION,
    Metric.HOURS_TO_RESOLUTION,
    Metric.SURVIVAL_30D,
    Metric.SURVIVAL_90D,
    Metric.AGB_CARBON,
    Metric.TOTAL_CARBON,
    Metric.NAIVE_OCCUPANCY,
    Metric.SPECIES_RICHNESS,
    Metric.BLANK_IMAGE_RATE,
]
INCIDENTS = {"metric": "bioguardia_incidents", "grain": "month"}


@pytest.fixture(scope="module")
def conn():
    with build() as connection:
        yield connection


@pytest.fixture(scope="module")
def context(conn):
    return duckdb_context(fixture_catalog(), conn)


def request(metric: Metric, grain: Grain, dimensions=()) -> dict:
    first, last = map(str, RANGES[grain])
    return {
        "metric": metric,
        "grain": grain,
        "start_date": first,
        "end_date": last,
        "dimensions": list(dimensions),
    }


@pytest.mark.parametrize("metric", list(Metric))
def test_a_metric_equals_its_reference_at_every_grain_and_dimension(context, conn, metric) -> None:
    info = context.catalog.metrics[metric]
    cases = [(grain, dimensions) for grain in info.grains for dimensions in ((), info.dimensions)]
    cases += [
        (grain, (dimension,))
        for grain in (info.grains[0], Grain.WHOLE_RANGE)
        for dimension in info.dimensions
    ]
    found = answers(context, [request(metric, *case) for case in cases])
    for (grain, dimensions), answered in zip(cases, found, strict=True):
        sql = reference_sql(metric, grain, dimensions, *RANGES[grain])
        expected = reference_rows(metric, grain, conn.execute(sql).fetchall())
        rows = answer_rows(answered, dimensions)
        assert any(value for _, value in expected), (grain, dimensions)
        assert same(metric, rows, expected), (grain, dimensions, rows, expected)


@pytest.mark.parametrize("metric", list(Metric))
def test_a_range_inside_a_period_has_the_values_of_the_days_it_covers(
    context, conn, metric
) -> None:
    """2 to 9 December is Wednesday to Wednesday, so every grain past the day covers more, and so
    does a whole range of a metric that has no days."""
    by_day = (Grain.HOUR, Grain.DAY)
    listed = context.catalog.metrics[metric].grains
    grains = [grain for grain in listed if grain not in by_day]
    dates = {"start_date": "2026-12-02", "end_date": "2026-12-09"}
    found = answers(context, [request(metric, grain) | dates for grain in grains])
    for grain, answered in zip(grains, found, strict=True):
        covers = [dt.date.fromisoformat(answered["covers"][end]) for end in ("first", "last")]
        exact = grain is Grain.WHOLE_RANGE and listed[0] in by_day
        assert (covers == [dt.date(2026, 12, 2), dt.date(2026, 12, 9)]) is exact
        sql = reference_sql(metric, grain, (), *covers)
        expected = reference_rows(metric, grain, conn.execute(sql).fetchall())
        assert same(metric, answer_rows(answered, ()), expected), (grain, answered, expected)


@pytest.mark.parametrize("metric", NOT_ADDITIVE)
def test_monthly_values_do_not_combine_into_the_value_of_the_range(context, metric) -> None:
    """Why the grain exists: neither their sum nor their mean is right."""
    dates = {"start_date": "2025-10-01", "end_date": "2026-12-31"}
    monthly, whole = answers(
        context, [request(metric, grain) | dates for grain in (Grain.MONTH, Grain.WHOLE_RANGE)]
    )
    values = [row[-1] for row in monthly["rows"] if row[-1] is not None]
    [[value]] = whole["rows"]
    assert len(values) > 1
    assert value != pytest.approx(sum(values))
    assert value != pytest.approx(sum(values) / len(values))


@pytest.mark.parametrize("metric", list(Metric))
def test_a_whole_range_has_the_days_and_notes_of_the_finest_grain(context, metric) -> None:
    """One value or many, the same days are behind them: 18 November to 3 December, with days
    before the first export and a failed one."""
    dates = {"start_date": "2026-11-18", "end_date": "2026-12-03"}
    finest = context.catalog.metrics[metric].grains[0]
    by_period, whole = answers(
        context, [request(metric, grain) | dates for grain in (finest, Grain.WHOLE_RANGE)]
    )
    for name in ("covers", "as_of", "missing_days", "newest_day", "stale", "notes"):
        assert whole[name] == by_period[name], name
    assert whole["missing_days"] and whole["notes"]


@pytest.mark.parametrize("metric", list(Metric))
def test_a_whole_range_without_data_is_one_unknown_value(context, metric) -> None:
    """No metric has a row in September 2026. A distinct count of nothing is 0, never null."""
    dates = {"start_date": "2026-09-01", "end_date": "2026-09-30"}
    dimension = context.catalog.metrics[metric].dimensions[0]
    whole, grouped = answers(
        context, [request(metric, Grain.WHOLE_RANGE, by) | dates for by in ((), (dimension,))]
    )
    assert whole["columns"] == [metric]
    assert whole["rows"] == [[0.0 if metric is Metric.SPECIES_RICHNESS else None]]
    assert "null, absent or 0" in whole["notes"][0]
    assert "unknown, not zero" in whole["notes"][0]
    assert grouped["rows"] == []


@pytest.mark.parametrize("grain", [Grain.QUARTER, Grain.WHOLE_RANGE])
@pytest.mark.parametrize("metric", [m for m, reference in REFERENCES.items() if reference.wrong])
def test_the_likeliest_wrong_formula_gives_another_result(conn, metric, grain) -> None:
    """Without this, the comparison could pass on data that cannot tell the two apart."""
    right, wrong = (
        reference_rows(
            metric,
            grain,
            conn.execute(
                reference_sql(metric, grain, (), *RANGES[grain], wrong=is_wrong)
            ).fetchall(),
        )
        for is_wrong in (False, True)
    )
    assert not same(metric, right, wrong)


def test_two_zones_under_one_code_fail_the_comparison() -> None:
    metric, grain, by_code = Metric.PATROL_MINUTES, Grain.DAY, (Dimension.ZONE_CODE,)
    with build() as conn:
        conn.execute(
            "UPDATE iceberg_readonly.bioguardia_shared.dim_bioguardia_zones"
            " SET zone_code = 'Z1' WHERE zone_id = 'Z2'"
        )
        sql = reference_sql(metric, grain, by_code, *RANGES[grain])
        expected = reference_rows(metric, grain, conn.execute(sql).fetchall())
        [found] = answers(
            duckdb_context(fixture_catalog(), conn), [request(metric, grain, by_code)]
        )
    assert not same(metric, answer_rows(found, by_code), expected)


def test_every_metric_has_a_reference_and_an_arrival() -> None:
    assert set(REFERENCES) == set(ARRIVAL) == set(Metric)


def test_no_metric_can_return_text(context) -> None:
    """A `max` or `min` over a text column would be a value nobody checked (rule 3)."""
    manifest = context.catalog.compiler.manifest
    kinds = {
        measure.name: measure.agg.value
        for model in manifest.semantic_models
        for measure in model.measures
    }
    for metric in manifest.metrics:
        if metric.name in set(Metric):
            used = {kinds[measure.name] for measure in metric.type_params.input_measures}
            assert used <= {"sum", "average", "count_distinct"}, metric.name


def test_a_severity_from_an_answer_can_be_sent_back_as_a_filter(context) -> None:
    severity = Dimension.INCIDENT_SEVERITY
    dates = {"start_date": "2026-11-01", "end_date": "2026-12-31"}
    everything = answer(context, **INCIDENTS, **dates, dimensions=[severity])
    column = everything["columns"].index(severity)
    seen = {row[column] for row in everything["rows"]}
    assert seen == {"1", "2", "3", "5"}

    def count(operator: str, value: str) -> float:
        filters = [{"field": severity, "operator": operator, "values": [value]}]
        return sum(
            row[-1] for row in answer(context, **INCIDENTS, **dates, filters=filters)["rows"]
        )

    for value in seen:
        rows = [row for row in everything["rows"] if row[column] == value]
        assert count("in", value) == sum(row[-1] for row in rows)
        assert count("in", value) + count("not_in", value) == 5


def day_range(first: str, last: str) -> dict:
    return {"first": f"2026-{first}", "last": f"2026-{last}"}


GAPS = [day_range("12-02", "12-02"), day_range("12-05", "12-06")]


@pytest.mark.parametrize("metric", list(Metric))
def test_the_as_of_day_of_a_past_period(context, metric) -> None:
    """November is over, and the exports are loaded from 25 November to 14 December."""
    found = answer(
        context, metric=metric, grain="month", start_date="2026-11-01", end_date="2026-11-30"
    )
    before = day_range("11-01", "11-24")
    if ARRIVAL[metric] is Arrival.NEXT_DAY:
        assert found["covers"] == day_range("11-01", "11-30")
        assert (found["as_of"], found["missing_days"]) == ("2026-12-01", [before])
        assert "Days with no loaded export: 24" in found["notes"][0]
    elif ARRIVAL[metric] is not Arrival.WITH_ITS_DAY:
        assert found["covers"] == day_range("11-01", "11-30")
        assert (found["as_of"], found["missing_days"]) == ("2026-12-14", [before, *GAPS])
        [note] = found["notes"]
        assert "also change with exports after their period, and 27 days" in note
    elif context.catalog.metrics[metric].grains[0] == Grain.WEEK:
        # The weeks of November's five Mondays: 2 to 30 November.
        assert found["covers"] == day_range("11-02", "12-06")
        assert found["as_of"] == "2026-12-04"
        assert "of the 35 days in `covers`" in found["notes"][0]
    else:
        assert (found["as_of"], found["missing_days"]) == ("2026-11-30", [before])
        assert "24 of the 30 days in `covers`" in found["notes"][0]
