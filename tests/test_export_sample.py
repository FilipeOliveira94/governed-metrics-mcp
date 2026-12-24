"""GMM-14: the export writes a sample the server accepts, or refuses and leaves the old one.

Gold is the DuckDB fixture, with a snapshot table per mart as Iceberg has. Its exports run from 25
November to 14 December 2026; 2, 5 and 6 December failed.
"""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import sys

import pytest
from fixtures.gold_duckdb import build
from fixtures.published import BUILD_ID, dbt_manifest, published_files, write_published
from fixtures.query import answer

from governed_metrics_mcp.policy.limits import LIMITS, Limit, LimitHit
from governed_metrics_mcp.sample import METRICS, TABLES, SampleError, sample_context
from governed_metrics_mcp.semantic.lineage import LineageIndex
from governed_metrics_mcp.semantic.manifest import ManifestError

sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / "scripts"))

import export_sample  # noqa: E402

DAY = dt.timedelta(days=1)
MONDAY = dt.date(2026, 12, 7)
DAYS_TABLE = "iceberg_readonly.bioguardia_shared.mart_bioguardia_export_days"
CODE_TEST = "test.open_data_platform.unique_dim_bioguardia_zones_zone_code.5f538083d7"


@pytest.fixture
def gold():
    """The fixture's tables, each written once, before its build was published."""
    with build() as conn:
        for name, table in TABLES.items():
            conn.execute(
                f'CREATE TABLE iceberg_readonly.{table.schema}."{name}$snapshots" AS'
                " SELECT 1 AS snapshot_id, TIMESTAMPTZ '2026-12-22 10:00:00+00' AS committed_at"
            )
        yield conn


@pytest.fixture
def run_sql(gold):
    return lambda sql: gold.execute(sql).fetchall()


@pytest.fixture
def manifests(tmp_path) -> pathlib.Path:
    folder = tmp_path / "latest"
    folder.mkdir()
    return write_published(folder)


@pytest.fixture
def old(tmp_path) -> pathlib.Path:
    folder = tmp_path / "sample"
    folder.mkdir()
    (folder / "sample.json").write_text("the old sample")
    return folder


def contents(folder: pathlib.Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in folder.iterdir()}


def refused(run_sql, manifests, old, match: str, error=SampleError) -> None:
    with pytest.raises(error, match=match):
        export_sample.export(run_sql, manifests, old)
    assert contents(old) == {"sample.json": b"the old sample"}


def test_the_server_answers_from_an_exported_sample(run_sql, manifests, old) -> None:
    info = export_sample.export(run_sql, manifests, old)

    assert info["build"] == BUILD_ID
    assert info["days"] == {"first": "2026-11-30", "last": "2026-12-14"}
    assert info["last_week"] == {"first": "2026-11-30", "last": "2026-12-06"}
    assert info["this_week"] == {"first": "2026-12-07", "last": "2026-12-13"}
    context = sample_context(old)
    assert tuple(context.catalog.metrics) == METRICS
    found = answer(
        context,
        metric="bioguardia_patrol_minutes",
        grain="week",
        start_date="2026-11-30",
        end_date="2026-12-13",
        dimensions=["zone__zone_code"],
    )
    # By hand from `fixtures/gold_duckdb.py`; the zone `unknown` has no code.
    order = [found["columns"].index(c) for c in ("metric_time__week", "zone__zone_code")]
    value = found["columns"].index("bioguardia_patrol_minutes")
    assert {(*(row[i] for i in order), row[value]) for row in found["rows"]} == {
        ("2026-11-30", "Z1", 30.0),
        ("2026-11-30", "Z2", 15.5),
        ("2026-11-30", "Z3", 60.0),
        ("2026-11-30", None, 5.0),
        ("2026-12-07", "Z3", 7.0),
    }
    # The failed exports of last week are in the sample as failed, not absent.
    assert found["missing_days"] == [
        {"first": "2026-12-02", "last": "2026-12-02"},
        {"first": "2026-12-05", "last": "2026-12-06"},
    ]


def test_it_reads_only_gold_tables_and_their_snapshots(gold, manifests, old) -> None:
    asked = []

    def run(sql: str):
        asked.append(sql)
        return gold.execute(sql).fetchall()

    export_sample.export(run, manifests, old)
    relations = {
        f'iceberg_readonly.{table.schema}."{name}{suffix}"'
        for name, table in TABLES.items()
        for suffix in ("", "$snapshots")
    }
    for sql in asked:
        assert sql.startswith("SELECT ") and "*" not in sql
        [relation] = [word for word in sql.split() if word.startswith("iceberg")]
        assert relation in relations
        assert sql.count("FROM") == 1


def test_it_keeps_the_whole_first_planting_month_that_an_answer_covers(
    gold, run_sql, manifests, old
) -> None:
    """1,830 days before 14 December 2026 is 10 December 2021, and answers widen to its month."""
    survival = "iceberg_readonly.bioguardia_restoration.mart_bioguardia_planting_survival"
    for month in ("2021-11-01", "2021-12-01"):
        gold.execute(
            f"INSERT INTO {survival} BY NAME SELECT * REPLACE (date '{month}' AS planted_month)"  # noqa: S608
            f" FROM (SELECT * FROM {survival} LIMIT 1)"
        )
    export_sample.export(run_sql, manifests, old)
    rows = (old / "mart_bioguardia_planting_survival.csv").read_text()
    assert ",2021-12-01," in rows and ",2021-11-01," not in rows


def test_the_command_says_why_it_wrote_nothing(monkeypatch, capsys, tmp_path) -> None:
    def fails(error: Exception):
        def export(*_):
            raise error

        return export

    monkeypatch.setattr(export_sample, "check_credentials", lambda _: None)
    for error, says in (
        (SampleError("Gold changed"), "export-sample: SampleError: Gold changed"),
        (LimitHit(Limit.TIMEOUT, LIMITS), "export-sample: a query passed the "),
    ):
        monkeypatch.setattr(export_sample, "export", fails(error))
        assert export_sample.main([str(tmp_path)]) == 1
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err.startswith(says)
    assert export_sample.main([]) == 2


def test_the_command_needs_the_read_only_credentials(monkeypatch, capsys, tmp_path) -> None:
    monkeypatch.setenv("GOVERNED_METRICS_TRINO_DIR", str(tmp_path))
    assert export_sample.main([str(tmp_path)]) == 1
    assert "export-sample: CredentialsError: " in capsys.readouterr().err


def test_weeks_without_the_days_for_a_comparison_are_refused(gold, run_sql, manifests, old) -> None:
    gold.execute(f"UPDATE {DAYS_TABLE} SET drop_landed = false")  # noqa: S608
    refused(run_sql, manifests, old, "no two whole weeks")


def test_a_table_without_a_snapshot_is_refused(gold, run_sql, manifests, old) -> None:
    gold.execute('DELETE FROM iceberg_readonly.bioguardia_shared."dim_bioguardia_zones$snapshots"')
    refused(run_sql, manifests, old, "dim_bioguardia_zones has no snapshot")


def test_a_table_newer_than_the_manifest_is_refused(gold, run_sql, manifests, old) -> None:
    gold.execute(
        'INSERT INTO iceberg_readonly.bioguardia_shared."dim_bioguardia_zones$snapshots" VALUES'
        " (2, TIMESTAMPTZ '2026-12-22 10:15:01+00')"
    )
    refused(run_sql, manifests, old, "dim_bioguardia_zones changed after build")


def test_gold_that_changes_while_it_is_read_is_refused(gold, manifests, old) -> None:
    def run(sql: str):
        rows = gold.execute(sql).fetchall()
        if "surviving_seedlings" in sql:
            gold.execute(
                'UPDATE iceberg_readonly.bioguardia_operations."mart_bioguardia_patrol_coverage'
                '$snapshots" SET snapshot_id = 2'
            )
        return rows

    refused(run, manifests, old, "Gold changed during the export")


def test_a_repeated_key_is_refused(gold, run_sql, manifests, old) -> None:
    zones = "iceberg_readonly.bioguardia_shared.dim_bioguardia_zones"
    gold.execute(f"INSERT INTO {zones} SELECT * FROM {zones} WHERE zone_id = 'Z1'")  # noqa: S608
    refused(run_sql, manifests, old, "dim_bioguardia_zones.csv cannot be loaded")


def test_a_sample_over_the_size_limit_is_refused(run_sql, manifests, old, monkeypatch) -> None:
    monkeypatch.setattr(export_sample, "MAX_BYTES", 50_000)
    refused(run_sql, manifests, old, "the limit is 50,000")


def without_the_test(manifest: dict) -> None:
    del manifest["nodes"][CODE_TEST]


def test_that_only_warns(manifest: dict) -> None:
    manifest["nodes"][CODE_TEST]["config"]["severity"] = "warn"


test_that_only_warns.__test__ = False


@pytest.mark.parametrize("change", [without_the_test, test_that_only_warns])
def test_a_manifest_without_the_zone_code_test_is_refused(run_sql, manifests, old, change) -> None:
    manifest = dbt_manifest()
    change(manifest)
    write_published(manifests, published_files(dbt=manifest))
    refused(run_sql, manifests, old, "no test that a zone code is one zone")


def test_a_manifest_that_does_not_match_its_hash_is_refused(run_sql, manifests, old) -> None:
    (manifests / "manifest.json").write_bytes(b"{}")
    refused(run_sql, manifests, old, "does not match its sha256", ManifestError)


def test_the_cut_manifest_keeps_the_lineage_and_nothing_else() -> None:
    whole = dbt_manifest()
    for node in whole["nodes"].values():
        node["compiled_code"] = "select secret"
    whole["nodes"]["model.other.silver_people"] = {
        "resource_type": "model",
        "database": "iceberg",
        "schema": "silver",
        "name": "silver_people",
        "alias": "silver_people",
    }
    whole["parent_map"]["model.other.silver_people"] = []
    body = export_sample.cut_manifest(json.dumps(whole).encode())

    assert b"select secret" not in body and b"silver_people" not in body
    zones = "iceberg_readonly.bioguardia_shared.dim_bioguardia_zones"
    for name, table in TABLES.items():
        relation = f"iceberg_readonly.{table.schema}.{name}"
        before, after = (
            LineageIndex(manifest, [relation]) for manifest in (json.dumps(whole).encode(), body)
        )
        assert before.behind([relation]) == after.behind([relation])
        assert after.is_checked_unique(zones, "zone_code")


def landed(first: dt.date, last: dt.date, *failed: dt.date) -> dict[dt.date, bool]:
    days = [first + DAY * n for n in range((last - first).days + 1)]
    return {day: day not in failed for day in days}


@pytest.mark.parametrize(
    ("days", "this_monday"),
    [
        # The day after this week brings its last evening, so a week that ends today is too new.
        (landed(MONDAY - 14 * DAY, MONDAY + 7 * DAY), MONDAY),
        (landed(MONDAY - 14 * DAY, MONDAY + 6 * DAY), MONDAY - 7 * DAY),
        (landed(MONDAY - 14 * DAY, MONDAY + 7 * DAY, MONDAY + 7 * DAY), MONDAY - 7 * DAY),
        # A day missing from this week moves the pair back; one missing from last week does not.
        (landed(MONDAY - 21 * DAY, MONDAY + 7 * DAY, MONDAY + 3 * DAY), MONDAY - 7 * DAY),
        (landed(MONDAY - 14 * DAY, MONDAY + 7 * DAY, MONDAY - 4 * DAY), MONDAY),
    ],
)
def test_the_weeks_are_the_latest_that_can_be_compared(days, this_monday) -> None:
    last_week, this_week = export_sample.pick_weeks(days)
    assert (this_week.first, this_week.last) == (this_monday, this_monday + 6 * DAY)
    assert (last_week.first, last_week.last) == (this_monday - 7 * DAY, this_monday - DAY)


@pytest.mark.parametrize(
    "days", [{}, landed(MONDAY, MONDAY + 7 * DAY), landed(MONDAY - 6 * DAY, MONDAY + 7 * DAY)]
)
def test_too_few_days_are_refused(days) -> None:
    with pytest.raises(SampleError, match="no two whole weeks"):
        export_sample.pick_weeks(days)
