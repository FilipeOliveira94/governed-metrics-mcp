"""GMM-16: the SQL a model wrote is one query on the allowed Gold tables, or it does not run."""

from __future__ import annotations

import pytest
import question_set as qs
from harness.sql_guard import SqlRefused, guarded

DATA = qs.load()
TABLES = frozenset(DATA["build"]["snapshots"])
COVERAGE = "iceberg_readonly.bioguardia_operations.mart_bioguardia_patrol_coverage"
ZONES = "iceberg_readonly.bioguardia_shared.dim_bioguardia_zones"
SILVER = "iceberg_readonly.silver_bioguardia.patrols"


def _guarded(sql: str, dialect: str = "trino", max_rows: int = 5_000) -> str:
    return guarded(sql, dialect, TABLES, max_rows)


@pytest.mark.parametrize(
    "sql",
    [
        # Other tables, wherever they stand.
        f"select * from {SILVER}",
        "select * from iceberg_readonly.olist_gold.mart_orders",
        "select * from iceberg_readonly.bioguardia_operations.mart_bioguardia_ranger_effort",
        "select * from iceberg.bioguardia_operations.mart_bioguardia_patrol_coverage",
        "select * from bioguardia_operations.mart_bioguardia_patrol_coverage",
        "select * from mart_bioguardia_patrol_coverage",
        f"select * from {COVERAGE} join {SILVER} on true",
        f"select * from {COVERAGE}, {SILVER}",
        f"select (select count(*) from {SILVER}) from {COVERAGE}",
        f"select * from {COVERAGE} where zone_id in (select zone_id from {SILVER})",
        f"select * from {COVERAGE} where exists (select 1 from {SILVER})",
        f"select * from (select * from {SILVER}) as x",
        f"with x as (select * from {SILVER}) select * from x",
        f"select 1 from {COVERAGE} union all select 1 from {SILVER}",
        f"select 1 from {COVERAGE} order by (select max(zone_id) from {SILVER})",
        f"select * from ({COVERAGE} cross join {SILVER})",
        f"select * from unnest((select array_agg(zone_id) from {SILVER})) as t(z)",
        # Metadata, and another state of a table.
        'select * from iceberg_readonly.bioguardia_shared."dim_bioguardia_zones$files"',
        'select * from iceberg_readonly.bioguardia_shared."dim_bioguardia_zones$snapshots"',
        "select * from iceberg_readonly.information_schema.columns",
        "select * from system.runtime.queries",
        f"select * from {COVERAGE} for version as of 5",
        f"select * from {COVERAGE} for timestamp as of timestamp '2026-12-01 00:00:00'",
        # Functions that return a table.
        "select * from table(iceberg_readonly.system.query(query => 'select 1'))",
        "select * from table(sequence(start => 1, stop => 5))",
        # Not one query.
        f"select 1 from {COVERAGE}; select 1 from {ZONES}",
        f"insert into {COVERAGE} select * from {COVERAGE}",
        f"delete from {COVERAGE}",
        f"update {COVERAGE} set zone_id = '1'",
        f"create table {COVERAGE}_2 as select * from {COVERAGE}",
        f"drop table {COVERAGE}",
        f"explain select * from {COVERAGE}",
        f"explain analyze select * from {COVERAGE}",
        "show tables",
        "set session query_max_run_time = '1h'",
        f"call iceberg_readonly.system.rollback_to_snapshot('{COVERAGE}', 1)",
        "",
        "   ;",
        "not sql at all (",
        # A CTE used where it is not defined.
        f"with b as (select * from a), a as (select * from {COVERAGE}) select * from b",
        "with a as (select * from a) select * from a",
        f"select * from (with a as (select 1 from {COVERAGE}) select * from a) join a on true",
        f"with recursive a(n) as (select 1 from {COVERAGE} union all select n + 1 from a)"
        " select * from a",
        # More rows than its limit says, or a limit that cannot be read.
        f"select * from {COVERAGE} order by 1 fetch first 5 rows with ties",
    ],
)
def test_refused_on_trino(sql) -> None:
    with pytest.raises(SqlRefused):
        _guarded(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "select * from read_csv('/etc/passwd')",
        "select * from read_text('/etc/passwd')",
        "select * from '/etc/passwd'",
        "select * from glob('*')",
        "from duckdb_secrets()",
        "from duckdb_settings()",
        "select * from query('select 1')",
        "select * from query_table('sqlite_master')",
        "select * from sqlite_master",
        "select * from information_schema.tables",
        "attach 'other.db'",
        "install httpfs",
        "load httpfs",
        "pragma database_list",
        "set enable_external_access = true",
        f"copy {COVERAGE} to 'out.csv'",
        f"copy (select * from {COVERAGE}) to 'out.csv'",
        f"select * from {COVERAGE} limit 10%",
        f"select * from {COVERAGE} limit 2 + 3",
        f"pivot {COVERAGE} on zone_id using sum(patrol_minutes)",
    ],
)
def test_refused_on_duckdb(sql) -> None:
    with pytest.raises(SqlRefused):
        _guarded(sql, "duckdb")


def test_a_refusal_says_what_is_allowed_and_repeats_nothing_from_the_query() -> None:
    with pytest.raises(SqlRefused, match="full name") as error:
        _guarded("select * from secret_table_name")
    assert "secret_table_name" not in str(error.value)


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("select zone_id from {t}", "LIMIT 11"),
        ("select zone_id from {t} limit 3", "LIMIT 3"),
        ("select zone_id from {t} limit 11", "LIMIT 11"),
        ("select zone_id from {t} limit 12", "LIMIT 11"),
        ("select zone_id from {t} limit all", "LIMIT 11"),
        ("select zone_id from {t} fetch first 4 rows only", "LIMIT 4"),
        ("select zone_id from {t} fetch first row only", "LIMIT 1"),
        ("select zone_id from {t} order by 1 offset 5", "OFFSET 5 LIMIT 11"),
        # The inner limit is not the one that counts.
        ("select * from (select zone_id from {t} limit 3) as x", "LIMIT 11"),
        ("select 1 from {t} union all select 2 from {t}", "LIMIT 11"),
        ("(select 1 from {t} limit 2) union all (select 2 from {t} limit 2)", "LIMIT 11"),
    ],
)
def test_the_outer_query_asks_for_one_row_more_than_the_limit(sql, expected) -> None:
    assert _guarded(sql.format(t=COVERAGE), max_rows=10).endswith(expected)


@pytest.mark.parametrize("name", sorted(qs.load_sql()))
def test_the_sql_behind_the_answers_passes(name) -> None:
    """The guard must not cost the baseline a right answer."""
    assert _guarded(qs.load_sql()[name]).startswith(("SELECT", "WITH"))


@pytest.mark.parametrize(
    "sql",
    [
        f'SELECT "zone_id" FROM {COVERAGE.upper()} AS c;',
        f"with a as (select 1 as x from {COVERAGE}), b as (select x from a) select A.x from A, b",
        f"with a as (select 1 as x from {COVERAGE}) select * from (select * from a) as s",
        f"with a as (select 1 as x from {COVERAGE})"
        " select * from a where exists (with b as (select x from a) select 1 from b)",
        # A calendar and a list of its own: neither reads a table.
        "select d from unnest(sequence(date '2026-12-07', date '2026-12-13')) as t(d)",
        "select * from (values (30), (90)) as t(check_day)",
        f"select z.zone_code, rank() over (order by sum(c.patrol_minutes) desc) from {COVERAGE} c"
        f" join {ZONES} z using (zone_id) group by 1 having sum(c.patrol_minutes) > 0 -- a remark",
    ],
)
def test_ordinary_sql_passes(sql) -> None:
    assert _guarded(sql)


def test_a_comment_cannot_carry_anything_to_the_database() -> None:
    for end in ("", ";"):
        assert "remark" not in _guarded(f"select 1 /* remark */ from {COVERAGE}{end} -- remark")


@pytest.mark.parametrize("dialect", ["trino", "duckdb"])
def test_a_very_long_condition_is_the_models_mistake(dialect) -> None:
    """Not a crash, which would count as a failure of the platform."""
    long = " or ".join(["zone_id = '1'"] * 5_000)
    with pytest.raises(SqlRefused, match="too deeply"):
        _guarded(f"select 1 from {COVERAGE} where {long}", dialect)


@pytest.mark.parametrize(
    ("literal", "written"),
    [
        ("decimal '0.95'", "DECIMAL(3, 2)"),
        ("decimal '-12.5'", "DECIMAL(3, 1)"),
        ("decimal '7'", "DECIMAL(1, 0)"),
        ("cast(zone_id as decimal)", "CAST(zone_id AS DECIMAL)"),
        ("cast('0.95' as decimal(10, 4))", "DECIMAL(10, 4)"),
    ],
)
def test_a_decimal_literal_keeps_its_digits(literal, written) -> None:
    """Trino reads `CAST('0.95' AS DECIMAL)`, which sqlglot makes of it, as 1."""
    assert written in _guarded(f"select {literal} from {COVERAGE}")
