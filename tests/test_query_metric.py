"""GMM-11: what an MCP client gets from `query_metric`, on the DuckDB fixture.

Expected numbers are worked out by hand from the rows in `fixtures/gold_duckdb.py`.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import itertools

import pytest
from fixtures.gold_duckdb import FAILED_EXPORTS, TODAY, build
from fixtures.published import dbt_manifest
from fixtures.query import answer, duckdb_context, fixture_catalog, total

from governed_metrics_mcp.policy.allowlist import FILTER_VALUES, Dimension, Metric
from governed_metrics_mcp.policy.prepare import EXPORT_SOURCE

OCCUPANCY = {"metric": "bioguardia_naive_occupancy"}
CODE, TYPE, RESERVE = "zone__zone_code", "zone__zone_type", "zone__reserve_name"


@pytest.fixture(scope="module")
def context():
    with build() as conn:
        yield duckdb_context(fixture_catalog(), conn)


def where(field: str, operator: str, *values: str) -> dict:
    return {"field": field, "operator": operator, "values": list(values)}


def day_range(first: str, last: str) -> dict:
    return {"first": f"2026-{first}", "last": f"2026-{last}"}


@pytest.mark.parametrize("order", list(itertools.permutations([CODE, TYPE, RESERVE])))
def test_each_value_is_under_its_own_column_in_any_order(context, order) -> None:
    """MetricFlow returns the columns in its own order, whatever the request's."""
    found = answer(context, start_date="2026-12-01", end_date="2026-12-02", dimensions=list(order))

    rows = [dict(zip(found["columns"], row, strict=True)) for row in found["rows"]]
    assert {row[CODE]: row for row in rows} == {
        code: {
            "metric_time__hour": f"2026-12-{hour}",
            CODE: code,
            TYPE: kind,
            RESERVE: reserve,
            "bioguardia_patrol_minutes": value,
        }
        for hour, code, kind, reserve, value in [
            ("01T08:00:00", "Z1", "core", "R-A", 30.0),
            ("01T08:00:00", "Z2", "buffer", "R-A", 15.5),
            ("01T09:00:00", "Z3", "core", "R-B", 60.0),
            # Its zone is not in the zone table.
            ("02T10:00:00", None, None, None, 5.0),
        ]
    }


@pytest.mark.parametrize(
    ("grain", "covers", "as_of", "rows"),
    [
        (
            "week",
            day_range("11-30", "12-13"),
            "2026-12-13",
            [["2026-11-30", 6 / 28], ["2026-12-07", 8 / 14]],
        ),
        # The weeks of 7 and 14 December. The loaded days end on 14 December.
        (
            "month",
            {"first": "2026-12-07", "last": "2027-01-03"},
            "2026-12-14",
            [["2026-12-01", 13 / 19]],
        ),
    ],
)
def test_a_wider_period_is_named_and_checked_whole(context, grain, covers, as_of, rows) -> None:
    dates = {"start_date": "2026-12-02", "end_date": "2026-12-09"}
    found = answer(context, **OCCUPANCY, grain=grain, **dates)

    assert found["covers"] == covers
    assert found["as_of"] == as_of
    assert [row[0] for row in found["rows"]] == [row[0] for row in rows]
    assert [row[1] for row in found["rows"]] == pytest.approx([row[1] for row in rows], abs=1e-9)


@pytest.mark.parametrize(
    ("first", "last", "as_of", "missing"),
    [
        # The next day's export brings the last evening's hours, so it counts too.
        ("12-03", "12-03", "2026-12-04", []),
        ("12-03", "12-04", "2026-12-04", [day_range("12-05", "12-05")]),
        ("12-02", "12-03", "2026-12-04", [day_range("12-02", "12-02")]),
        ("12-04", "12-07", "2026-12-08", [day_range("12-05", "12-06")]),
        ("12-04", "12-06", "2026-12-07", [day_range("12-05", "12-06")]),
        ("12-13", "12-20", "2026-12-14", [day_range("12-15", "12-21")]),
        ("11-23", "11-26", "2026-11-27", [day_range("11-23", "11-24")]),
        # 8 December is missing in the finance export only.
        ("12-08", "12-08", "2026-12-09", []),
    ],
)
def test_missing_days_are_reported_wherever_they_are(context, first, last, as_of, missing) -> None:
    found = answer(context, start_date=f"2026-{first}", end_date=f"2026-{last}")

    assert found["as_of"] == as_of
    assert found["missing_days"] == missing
    assert any("no loaded export" in note for note in found["notes"]) is bool(missing)


@pytest.mark.parametrize(
    ("first", "last", "next_day"), [("08-01", "08-30", "08-31"), ("12-20", "12-30", "12-31")]
)
def test_a_range_without_data_is_unknown_and_not_zero(context, first, last, next_day) -> None:
    found = answer(context, start_date=f"2026-{first}", end_date=f"2026-{last}")

    assert (found["rows"], found["as_of"]) == ([], None)
    assert found["missing_days"] == [day_range(first, next_day)]
    assert found["newest_day"] == "2026-12-14"
    [note] = found["notes"]
    assert "unknown, not zero" in note


def test_values_on_a_day_that_did_not_load_are_called_incomplete(context) -> None:
    """The export of 2 December failed, but 5 minutes of it came with the next one."""
    found = answer(context, start_date="2026-12-02", end_date="2026-12-02")

    assert (total(found), found["as_of"]) == (5.0, "2026-12-03")
    [note] = found["notes"]
    assert "values that include such a day or the day before are incomplete" in note


def test_a_loaded_day_without_rows_is_not_missing(context) -> None:
    """Nobody patrolled on 3 December, and the answer does not blame the data."""
    found = answer(context, start_date="2026-12-03", end_date="2026-12-03")
    assert (found["rows"], found["missing_days"], found["notes"]) == ([], [], [])


def test_old_data_is_reported_for_any_range(context) -> None:
    late = dataclasses.replace(context, today=lambda: TODAY + dt.timedelta(days=1))
    dates = {"start_date": "2026-12-03", "end_date": "2026-12-03"}

    assert (answer(context, **dates)["stale"], answer(late, **dates)["stale"]) == (False, True)
    assert answer(late, **dates)["notes"] == [
        "The data is old: the platform's newest loaded day is 2026-12-14, 3 days ago."
    ]


def test_an_empty_export_table_is_reported() -> None:
    with build() as conn:
        conn.execute("DELETE FROM iceberg_readonly.bioguardia_shared.mart_bioguardia_export_days")
        found = answer(duckdb_context(fixture_catalog(), conn))

    assert (found["as_of"], found["newest_day"], found["stale"]) == (None, None, True)
    assert found["missing_days"] == [day_range("11-30", "12-14")]
    assert "no loaded day at all" in " ".join(found["notes"])


def test_a_build_in_progress_never_makes_an_answer_look_newer() -> None:
    """ODP writes the marts first and the loaded days last, so the rows can be ahead (GMM-31)."""
    dates = {"start_date": "2026-12-01", "end_date": "2026-12-13"}
    with build() as conn:
        context = duckdb_context(fixture_catalog(), conn)
        done = answer(context, **dates)
        # The same rows, while the record still ends on 10 December.
        conn.execute(
            "DELETE FROM iceberg_readonly.bioguardia_shared.mart_bioguardia_export_days"
            " WHERE export_date > DATE '2026-12-10'"
        )
        running = answer(context, **dates)

    assert running["rows"] == done["rows"]
    assert done["rows"][-1][0] == "2026-12-13T05:00:00"
    assert (running["as_of"], done["as_of"]) == ("2026-12-10", "2026-12-14")
    assert running["newest_day"] == "2026-12-10"
    assert running["missing_days"][-1] == day_range("12-11", "12-14")
    assert "incomplete" in running["notes"][0]


@pytest.mark.parametrize("operator", ["in", "not_in"])
@pytest.mark.parametrize(
    ("field", "values", "unknown"),
    [
        (CODE, ["Z1"], []),
        # A real zone that nobody patrolled.
        (CODE, ["Z4"], []),
        (CODE, ["Z1", "z1", "Z9", "Z9"], ["z1", "Z9"]),
        (RESERVE, ["Estação C", "Estacao C"], ["Estacao C"]),
        (RESERVE, ["O'Brien", "R-A') OR ('a' IN ('a"], ["O'Brien", "R-A') OR ('a' IN ('a"]),
    ],
)
def test_a_value_that_does_not_exist_is_named(context, field, values, unknown, operator) -> None:
    found = answer(context, filters=[where(field, operator, *values)])

    assert found["unknown_values"] == ([{"field": field, "values": unknown}] if unknown else [])
    assert any("unknown_values" in note for note in found["notes"]) is bool(unknown)


def test_each_filter_reports_its_own_unknown_values(context) -> None:
    species = "species__scientific_name"
    filters = [where(CODE, "in", "Z9"), where(species, "not_in", "Bryops serrana", "Bryops")]
    found = answer(context, **OCCUPANCY, grain="week", filters=filters)
    assert found["unknown_values"] == [
        {"field": CODE, "values": ["Z9"]},
        {"field": species, "values": ["Bryops"]},
    ]


def test_a_misspelt_value_leaves_the_numbers_as_they_are(context) -> None:
    assert total(answer(context, filters=[where(CODE, "in", "Z9")])) == 0
    assert total(answer(context, filters=[where(CODE, "not_in", "Z9")])) == 117.5
    # A plain NOT IN would drop the 5 minutes in a zone the zone table does not have.
    assert total(answer(context, filters=[where(CODE, "not_in", "Z1", "Z2")])) == 72.0


def test_the_allowlisted_metrics_read_only_the_export_that_is_checked() -> None:
    """A metric that reads another export would get its as-of day from the wrong one."""
    catalog, manifest = fixture_catalog(), dbt_manifest()
    models = {
        measure.name: model.node_relation.alias
        for model in catalog.compiler.manifest.semantic_models
        for measure in model.measures
    }
    metrics = {metric.name: metric for metric in catalog.compiler.manifest.metrics}

    def exports(node: str) -> set[str]:
        """The exports a table is built from, through every table in between."""
        kind, *_, name = node.split(".")
        if kind == "source":
            # <source>__<table>. The other sources are ODP's own records.
            return {name.split("__")[0]} if "__" in name else set()
        # Two tables about the exports themselves read all of them and give a metric no values:
        # the loaded days, and the list of days a build has to redo.
        if name in {"gold_bioguardia_export_days", "gold_pending_changes"}:
            return set()
        return set().union(*map(exports, manifest["parent_map"][node]))

    for name in Metric:
        inputs = metrics[name].type_params.input_measures
        marts = {models[measure.name] for measure in inputs}
        found = [exports(f"model.open_data_platform.{mart}") for mart in marts]
        assert set().union(*found) == {EXPORT_SOURCE}, name
    assert EXPORT_SOURCE in FAILED_EXPORTS


def test_the_values_of_every_open_field_can_be_looked_up(context) -> None:
    """A field without a closed list needs a table to look its values up in."""
    for name in Dimension:
        info = next(i for i in context.catalog.metrics.values() if name in i.dimensions)
        known = (FILTER_VALUES[name] or ("Nowhere",))[0]
        filters = [where(name, "in", known)]
        found = answer(context, metric=info.name, grain=info.grains[0], filters=filters)
        assert bool(found["unknown_values"]) is (known == "Nowhere"), name
