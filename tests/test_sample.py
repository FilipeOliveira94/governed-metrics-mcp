"""GMM-14: the committed sample holds Gold aggregates only, and its server keeps every rule."""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import pathlib
import shutil

import duckdb
import pytest
from fixtures.query import answer, answers, call, fixture_catalog
from fixtures.reference import answer_rows, reference_rows, reference_sql, same
from fixtures.scratch_log import scratch_log
from mcp import Client

from governed_metrics_mcp import sample
from governed_metrics_mcp.policy.allowlist import PERSONAL_COLUMN, Grain, Metric
from governed_metrics_mcp.policy.limits import Limit, LimitHit, Limits
from governed_metrics_mcp.policy.prepare import prepare_sql
from governed_metrics_mcp.policy.relations import tables_read
from governed_metrics_mcp.policy.request import MetricRequest
from governed_metrics_mcp.sample import (
    METRICS,
    SAMPLE_DIR,
    TABLES,
    SampleError,
    load_tables,
    read_info,
    sample_context,
)
from governed_metrics_mcp.semantic.engine import Dialect
from governed_metrics_mcp.semantic.manifest import ManifestError
from governed_metrics_mcp.server.app import create_server
from governed_metrics_mcp.server.tools import TOOLS

INFO = read_info(SAMPLE_DIR)
DAY = dt.timedelta(days=1)
CODE = "zone__zone_code"
PATROLS = {
    "metric": Metric.PATROL_MINUTES,
    "grain": "day",
    "start_date": str(INFO.days.first),
    "end_date": str(INFO.days.last),
}
PLANTED = {"start_date": "2025-01-01", "end_date": str(INFO.days.last)}
# A new column or table in the sample is a decision, so the test has its own copy of the list.
COLUMNS = {
    "mart_bioguardia_patrol_coverage": "zone_id,hour_start,patrol_minutes",
    "mart_bioguardia_planting_survival": (
        "zone_id,species_id,planted_month,check_day,seedlings_checked,surviving_seedlings"
    ),
    "dim_bioguardia_zones": "zone_id,zone_code,zone_type,reserve_name,uf",
    "dim_bioguardia_species": "species_id,scientific_name,taxon_group",
    "mart_bioguardia_export_days": "source_id,export_date,drop_landed",
}


@pytest.fixture(scope="module")
def context():
    return sample_context()


@pytest.fixture
def copy(tmp_path) -> pathlib.Path:
    return shutil.copytree(SAMPLE_DIR, tmp_path / "sample")


def rewrite(folder: pathlib.Path, table: str, change) -> None:
    """Change a table's lines, and its hash and row count in `sample.json` to match."""
    path = folder / f"{table}.csv"
    lines = change(path.read_text().splitlines())
    path.write_text("\n".join(lines) + "\n")
    info = json.loads((folder / "sample.json").read_text())
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    info["tables"][table] = {"rows": len(lines) - 1, "sha256": digest}
    (folder / "sample.json").write_text(json.dumps(info))


def test_the_sample_is_these_files_with_these_columns() -> None:
    manifests = {"manifest.json", "semantic_manifest.json", "run.json", "sample.json"}
    assert {path.name for path in SAMPLE_DIR.iterdir()} == manifests | {f"{t}.csv" for t in COLUMNS}
    for table, columns in COLUMNS.items():
        with (SAMPLE_DIR / f"{table}.csv").open() as file:
            assert file.readline().rstrip("\n") == columns
        assert not any(PERSONAL_COLUMN.fullmatch(column) for column in columns.split(","))


def test_the_sample_is_under_its_size_limit() -> None:
    # The same number as MAX_BYTES in scripts/export_sample.py, decided at planning.
    assert 0 < sum(path.stat().st_size for path in SAMPLE_DIR.iterdir()) <= 2_000_000


def test_the_sample_is_two_whole_loaded_weeks_and_the_day_after() -> None:
    with load_tables(SAMPLE_DIR, INFO) as conn:
        loaded = {
            day
            for (day,) in conn.execute(
                "SELECT export_date FROM iceberg_readonly.bioguardia_shared"
                ".mart_bioguardia_export_days WHERE drop_landed"
            ).fetchall()
        }
    monday = INFO.this_week.first
    assert monday.weekday() == 0
    assert INFO.this_week.last == monday + 6 * DAY
    assert (INFO.last_week.first, INFO.last_week.last) == (monday - 7 * DAY, monday - DAY)
    assert INFO.days.first == INFO.last_week.first
    assert {monday + n * DAY for n in range(8)} <= loaded


def test_a_column_that_is_not_listed_stops_the_server(copy) -> None:
    rewrite(
        copy,
        "mart_bioguardia_patrol_coverage",
        lambda lines: [lines[0] + ",patrol_id", *(f"{line},PTR-1" for line in lines[1:])],
    )
    with pytest.raises(SampleError, match="does not have the columns"):
        sample_context(copy)


@pytest.mark.parametrize("table", list(TABLES))
def test_two_rows_for_one_key_stop_the_server(copy, table) -> None:
    rewrite(copy, table, lambda lines: [*lines, lines[-1]])
    with pytest.raises(SampleError, match="cannot be loaded") as refused:
        sample_context(copy)
    assert refused.value.__cause__ is None


def test_a_changed_table_stops_the_server(copy) -> None:
    path = copy / "mart_bioguardia_patrol_coverage.csv"
    path.write_text(path.read_text().replace(",60.0\n", ",61.0\n", 1))
    with pytest.raises(SampleError, match="does not match its sha256"):
        sample_context(copy)


@pytest.mark.parametrize("name", ["manifest.json", "semantic_manifest.json"])
def test_a_changed_manifest_file_stops_the_server(copy, name) -> None:
    (copy / name).write_bytes((copy / name).read_bytes() + b"\n")
    with pytest.raises(ManifestError, match="does not match its sha256"):
        sample_context(copy)


def test_files_of_two_builds_stop_the_server(copy) -> None:
    info = json.loads((copy / "sample.json").read_text()) | {"build": "20260101T000000Z__other"}
    (copy / "sample.json").write_text(json.dumps(info))
    with pytest.raises(SampleError, match="different builds"):
        sample_context(copy)


@pytest.mark.parametrize("name", ["sample.json", "dim_bioguardia_zones.csv"])
def test_a_missing_file_stops_the_server(copy, name) -> None:
    (copy / name).unlink()
    with pytest.raises(SampleError, match="cannot read"):
        sample_context(copy)


def test_the_command_says_why_it_does_not_start(copy, monkeypatch, capsys, tmp_path) -> None:
    monkeypatch.delenv("GOVERNED_METRICS_AUDIT_LOG", raising=False)
    assert sample.main() == 2
    assert "sample: not starting: " in capsys.readouterr().err

    monkeypatch.setenv("GOVERNED_METRICS_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    (copy / "sample.json").unlink()
    monkeypatch.setattr(sample, "sample_context", lambda: sample_context(copy))
    assert sample.main() == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "sample: not starting: cannot read " in captured.err


def test_the_server_lists_the_metrics_of_the_sample_and_refuses_the_others(context) -> None:
    async def listed():
        async with Client(create_server(context, TOOLS, scratch_log())) as client:
            return (await client.call_tool("list_metrics", {})).structured_content["metrics"]

    assert [metric["name"] for metric in asyncio.run(listed())] == list(METRICS)
    others = set(Metric) - set(METRICS)
    assert len(others) == 16
    for metric in others:
        for tool in ("query_metric", "explain_metric"):
            refused = call(context, tool, **PATROLS | {"metric": metric, "grain": "year"})
            assert refused.is_error
            assert f"Use one of: {', '.join(METRICS)}." in refused.content[0].text
    # The catalog that the Trino server loads is not narrowed.
    assert set(fixture_catalog().metrics) == set(Metric)


@pytest.mark.parametrize("metric", METRICS)
def test_a_metric_reads_only_the_sample_and_equals_hand_written_sql(context, metric) -> None:
    info = context.catalog.metrics[metric]
    tables = {f"iceberg_readonly.{table.schema}.{name}" for name, table in TABLES.items()}
    patrols = metric in (Metric.PATROL_MINUTES, Metric.PATROLLED_ZONE_HOURS)
    days = INFO.this_week if patrols else INFO.days
    first, last = str(days.first) if patrols else PLANTED["start_date"], str(days.last)
    cases = [
        (grain, by)
        for grain in info.grains
        for by in [(), *((dimension,) for dimension in info.dimensions)]
        # By hour every zone is more rows than one answer may have.
        if not (grain is Grain.HOUR and by)
    ]
    requests = [
        {"metric": metric, "grain": grain, "start_date": first, "end_date": last}
        | {"dimensions": list(by)}
        for grain, by in cases
    ]
    with load_tables(SAMPLE_DIR, INFO) as conn:
        for (grain, by), found in zip(cases, answers(context, requests), strict=True):
            request = MetricRequest(metric, grain, days.first, days.last, by)
            sql = prepare_sql(request, context.catalog, Dialect.DUCKDB)
            assert tables_read(sql, Dialect.DUCKDB) <= tables
            covers = [dt.date.fromisoformat(found["covers"][k]) for k in ("first", "last")]
            rows = conn.execute(reference_sql(metric, grain, by, *covers)).fetchall()
            expected = reference_rows(metric, grain, rows)
            assert any(value for _, value in expected)
            assert same(metric, answer_rows(found, by), expected), (grain, by)


def test_it_answers_by_zone_code(context) -> None:
    grouped = answer(context, **PATROLS | {"grain": "whole_range"}, dimensions=[CODE])
    [zone, *_] = [row[grouped["columns"].index(CODE)] for row in grouped["rows"]]
    one = {"field": CODE, "operator": "in", "values": [zone]}
    filtered = answer(context, **PATROLS | {"grain": "whole_range"}, filters=[one])
    assert len(filtered["rows"]) == 1 and filtered["unknown_values"] == []


@pytest.mark.parametrize(
    ("changes", "says"),
    [
        ({"grain": "hour", "start_date": "2026-01-01"}, "the limit at hour grain is 31 days"),
        ({"grain": "hour", "dimensions": [CODE]}, "more than 5,000 rows, the row limit"),
    ],
)
def test_the_range_and_row_limits_hold(context, changes, says) -> None:
    refused = call(context, **PATROLS | changes)
    assert refused.is_error
    assert says in refused.content[0].text


def test_the_time_limit_holds() -> None:
    slow = "SELECT sum(a.range * b.range) FROM range(10000000) a, range(1000000) b"
    with pytest.raises(LimitHit) as hit:
        sample_context(limits=Limits(timeout_seconds=0.3)).run_sql(slow)
    assert hit.value.limit is Limit.TIMEOUT


def test_an_answer_says_how_old_the_sample_is_and_what_it_leaves_out(context) -> None:
    """The clock is the real one: nothing makes the fixed days look recent."""
    found = answer(context, **PATROLS | {"start_date": "2026-11-28"})
    assert found["as_of"] == found["newest_day"] == str(INFO.days.last)
    assert {"first": "2026-11-28", "last": "2026-11-29"} in found["missing_days"]
    assert found["stale"] is True
    assert any("The data is old" in note for note in found["notes"])


def test_the_connection_reads_nothing_but_the_sample(context) -> None:
    for sql in (
        f"SELECT * FROM read_csv('{SAMPLE_DIR / 'dim_bioguardia_zones.csv'}')",  # noqa: S608
        "SET enable_external_access = true",
    ):
        with pytest.raises(duckdb.Error):
            context.run_sql(sql)
