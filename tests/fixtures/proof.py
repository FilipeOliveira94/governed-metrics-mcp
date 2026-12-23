"""The five GMM-5 proof queries, shared by the DuckDB and Trino legs."""

from __future__ import annotations

import datetime as dt
import math
import pathlib
from dataclasses import dataclass

MANIFEST_PATH = pathlib.Path(__file__).with_name("semantic_manifest.json")

# The DuckDB fixture's period: two ISO weeks, with rows on both sides.
START = dt.datetime(2026, 11, 30)
END = dt.datetime(2026, 12, 13, 23, 59, 59)


@dataclass(frozen=True)
class ProofQuery:
    key: str
    metrics: tuple[str, ...]
    group_by: tuple[str, ...]


PROOF_QUERIES = (
    ProofQuery("sum_by_hour", ("bioguardia_patrol_minutes",), ("metric_time__hour",)),
    ProofQuery(
        "ratio_by_week_species",
        ("bioguardia_naive_occupancy",),
        ("metric_time__week", "species"),
    ),
    ProofQuery(
        "average_by_week", ("bioguardia_mean_weekly_shannon_index",), ("metric_time__week",)
    ),
    ProofQuery("semi_additive_period", ("bioguardia_total_carbon_stock_mg",), ()),
    ProofQuery(
        "sum_by_hour_reserve",
        ("bioguardia_patrol_minutes",),
        ("metric_time__hour", "zone__reserve_name"),
    ),
)

# Hand-written SQL for each proof query, read straight from the marts, with the period
# MetricFlow uses: hour and week bounds as given, whole months for the semi-additive total.
# P4 compares MetricFlow with it on Trino; CI checks it on the DuckDB fixture too.
GOLD = "iceberg_readonly"


def reference_sql(start: dt.datetime, end: dt.datetime) -> dict[str, str]:
    """The reference SQL per query key, for a period of whole ISO weeks."""
    day_start, day_end = start.date().isoformat(), end.date().isoformat()
    return {
        "sum_by_hour": f"""
            SELECT hour_start, SUM(patrol_minutes)
            FROM {GOLD}.bioguardia_operations.mart_bioguardia_patrol_coverage
            WHERE hour_start >= timestamp '{start}' AND hour_start <= timestamp '{end}'
            GROUP BY hour_start ORDER BY hour_start""",
        "ratio_by_week_species": f"""
            SELECT week_start, species_id,
                   CAST(SUM(camera_days_detected) AS DOUBLE) / NULLIF(SUM(camera_days_active), 0)
            FROM {GOLD}.bioguardia_biodiversity.mart_bioguardia_camera_occupancy
            WHERE week_start BETWEEN date '{day_start}' AND date '{day_end}'
            GROUP BY week_start, species_id ORDER BY week_start, species_id""",
        "average_by_week": f"""
            SELECT week_start, AVG(shannon_index)
            FROM {GOLD}.bioguardia_biodiversity.mart_bioguardia_zone_diversity
            WHERE week_start BETWEEN date '{day_start}' AND date '{day_end}'
            GROUP BY week_start ORDER BY week_start""",
        "semi_additive_period": f"""
            WITH stock AS (
                SELECT zone_id, month_start, total_carbon_stock_mg
                FROM {GOLD}.bioguardia_restoration.mart_bioguardia_carbon_stock
                WHERE month_start >= date_trunc('month', date '{day_start}')
                  AND month_start <= date_trunc('month', date '{day_end}')
                  AND total_carbon_stock_mg IS NOT NULL
            ), latest AS (
                SELECT zone_id, MAX(month_start) AS month_start FROM stock GROUP BY zone_id
            )
            SELECT SUM(s.total_carbon_stock_mg)
            FROM stock s JOIN latest l
              ON s.zone_id = l.zone_id AND s.month_start = l.month_start""",
        "sum_by_hour_reserve": f"""
            SELECT p.hour_start, z.reserve_name, SUM(p.patrol_minutes)
            FROM {GOLD}.bioguardia_operations.mart_bioguardia_patrol_coverage p
            LEFT JOIN {GOLD}.bioguardia_shared.dim_bioguardia_zones z ON p.zone_id = z.zone_id
            WHERE p.hour_start >= timestamp '{start}' AND p.hour_start <= timestamp '{end}'
            GROUP BY p.hour_start, z.reserve_name ORDER BY p.hour_start, z.reserve_name""",
    }


# Ratios and averages within 1e-9; counts and sums exact.
APPROXIMATE = frozenset({"ratio_by_week_species", "average_by_week"})


def _normal(value):
    if isinstance(value, dt.date) and not isinstance(value, dt.datetime):
        return dt.datetime.combine(value, dt.time())
    if isinstance(value, dt.datetime):
        return value.replace(tzinfo=None)
    return value


def fetch_rows(cursor, sql: str) -> list[tuple]:
    """Rows with dates as datetimes, sorted with NULLs last, for comparing engines."""
    cursor.execute(sql)
    rows = [tuple(_normal(v) for v in row) for row in cursor.fetchall()]
    return sorted(rows, key=lambda r: tuple((v is None, v) for v in r))


def assert_rows_match(key: str, actual: list[tuple], expected: list[tuple]) -> None:
    assert len(actual) == len(expected), (key, len(actual), len(expected))
    for a, e in zip(actual, expected, strict=True):
        assert a[:-1] == e[:-1], (key, a, e)
        if key in APPROXIMATE and a[-1] is not None and e[-1] is not None:
            assert math.isclose(a[-1], e[-1], rel_tol=0, abs_tol=1e-9), (key, a, e)
        else:
            assert a[-1] == e[-1], (key, a, e)
