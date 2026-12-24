"""Hand-written SQL for every served metric, straight from the marts (GMM-13).

MetricFlow and the server's compiler are not used, so an answer that equals it is right on its own.
One statement per metric, keyed by `Metric`: a metric without one fails the tests. The same text
runs on DuckDB in CI and on Trino in `integration/test_metrics_trino.py`.

The placeholders are the period, the dimensions, the joins they need and the range. The range is
whole periods; `whole_range` has no period, so a statement gives one value for all of it. A zone is
grouped by its id, so two zones under one code give two rows and the comparison with the answer
fails.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass

from governed_metrics_mcp.policy.allowlist import Dimension, Grain, Metric

GOLD = "iceberg_readonly.bioguardia"


@dataclass(frozen=True)
class Reference:
    sql: str
    # The time column, and a replacement in `sql` that makes the likeliest wrong formula.
    time: str
    wrong: tuple[str, str] | None = None


def _survival(check_day: int) -> Reference:
    return Reference(
        f"""
        SELECT {{keys}}
               CAST(SUM(m.surviving_seedlings) AS DOUBLE) / NULLIF(SUM(m.seedlings_checked), 0)
        FROM {GOLD}_restoration.mart_bioguardia_planting_survival m {{joins}}
        WHERE {{range}} AND m.check_day = {check_day}
        {{groups}}""",
        "m.planted_month",
        # Every lot counts the same, whatever its size.
        (
            "CAST(SUM(m.surviving_seedlings) AS DOUBLE) / NULLIF(SUM(m.seedlings_checked), 0)",
            "AVG(m.survival_pct) / 100",
        ),
    )


def _carbon(column: str) -> Reference:
    return Reference(
        f"""
        SELECT {{keys}}SUM(m.{column})
        FROM (
            SELECT m.zone_id, m.month_start, m.{column},
                   ROW_NUMBER() OVER (
                       PARTITION BY {{period}} m.zone_id ORDER BY m.month_start DESC
                   ) AS newest
            FROM {GOLD}_restoration.mart_bioguardia_carbon_stock m
            WHERE {{range}} AND m.{column} IS NOT NULL
        ) m {{joins}}
        WHERE m.newest = 1
        {{groups}}""",
        "m.month_start",
        ("m.newest = 1", "m.newest >= 1"),
    )


def _detections(method: str) -> Reference:
    return Reference(
        f"""
        SELECT {{keys}}SUM(m.detection_count)
        FROM {GOLD}_biodiversity.mart_bioguardia_species_activity m {{joins}}
        WHERE {{range}} AND m.method = '{method}'
        {{groups}}""",
        "m.week_start",
        (f"m.method = '{method}'", "m.method IS NOT NULL"),
    )


def _alerts(value: str, only: str = "", wrong: tuple[str, str] | None = None) -> Reference:
    return Reference(
        f"""
        SELECT {{keys}}{value}
        FROM {GOLD}_operations.mart_bioguardia_alert_response m {{joins}}
        WHERE {{range}} {only}
        {{groups}}""",
        "m.detected_on",
        wrong,
    )


def _incidents(value: str, wrong: tuple[str, str] | None = None) -> Reference:
    return Reference(
        f"""
        SELECT {{keys}}{value}
        FROM {GOLD}_operations.mart_bioguardia_incident_lifecycle m {{joins}}
        WHERE {{range}}
        {{groups}}""",
        "m.reported_day",
        wrong,
    )


def _mart(mart: str, time: str, value: str, wrong: tuple[str, str] | None = None) -> Reference:
    return Reference(
        f"""
        SELECT {{keys}}{value}
        FROM {GOLD}_{mart} m {{joins}}
        WHERE {{range}}
        {{groups}}""",
        time,
        wrong,
    )


_PATROLS = ("operations.mart_bioguardia_patrol_coverage", "m.hour_start")
_NOTICES = ("operations.mart_bioguardia_enforcement_outcomes", "m.issued_month")
_CAMERAS = ("biodiversity.mart_bioguardia_camera_effort", "m.week_start")
_OCCUPANCY = "CAST(SUM(m.camera_days_detected) AS DOUBLE) / NULLIF(SUM(m.camera_days_active), 0)"
_BLANK = "CAST(SUM(m.blank_image_count) AS DOUBLE) / NULLIF(SUM(m.image_count), 0)"
_CONFIRMED = "AND m.validation_status = 'confirmed'"

REFERENCES: dict[Metric, Reference] = {
    Metric.PATROL_MINUTES: _mart(
        *_PATROLS, "SUM(m.patrol_minutes)", ("SUM(m.patrol_minutes)", "SUM(m.fix_count) * 10")
    ),
    Metric.PATROLLED_ZONE_HOURS: _mart(*_PATROLS, "COUNT(*)", ("COUNT(*)", "SUM(m.patrol_count)")),
    Metric.DEFORESTATION_ALERTS: _alerts("COUNT(*)"),
    Metric.CONFIRMED_ALERTS: _alerts("COUNT(*)", _CONFIRMED, (_CONFIRMED, "")),
    Metric.DAYS_TO_VALIDATION: _alerts(
        "AVG(CAST(m.days_to_validation AS DOUBLE))",
        wrong=(
            "AVG(CAST(m.days_to_validation AS DOUBLE))",
            "CAST(SUM(m.days_to_validation) AS DOUBLE) / COUNT(*)",
        ),
    ),
    Metric.INCIDENTS: _incidents("COUNT(*)"),
    Metric.RESOLVED_INCIDENTS: _incidents(
        "SUM(CASE WHEN m.status IN ('closed', 'dismissed') THEN 1 ELSE 0 END)",
        ("IN ('closed', 'dismissed')", "IN ('closed')"),
    ),
    Metric.HOURS_TO_RESOLUTION: _incidents(
        "AVG(m.hours_to_resolution)", ("m.hours_to_resolution", "m.hours_to_current_status")
    ),
    Metric.INFRACTION_NOTICES: _mart(*_NOTICES, "SUM(m.notices)", ("SUM(m.notices)", "COUNT(*)")),
    Metric.FINES_BRL: _mart(*_NOTICES, "SUM(m.fine_amount_brl)"),
    Metric.SURVIVAL_30D: _survival(30),
    Metric.SURVIVAL_90D: _survival(90),
    Metric.SURVIVAL_365D: _survival(365),
    Metric.AGB_CARBON: _carbon("agb_carbon_stock_mg"),
    Metric.TOTAL_CARBON: _carbon("total_carbon_stock_mg"),
    Metric.NAIVE_OCCUPANCY: _mart(
        "biodiversity.mart_bioguardia_camera_occupancy",
        "m.week_start",
        _OCCUPANCY,
        (_OCCUPANCY, "AVG(m.naive_occupancy)"),
    ),
    Metric.SPECIES_RICHNESS: _mart(
        "biodiversity.mart_bioguardia_species_activity",
        "m.week_start",
        "COUNT(DISTINCT m.species_id)",
        ("COUNT(DISTINCT m.species_id)", "COUNT(m.species_id)"),
    ),
    Metric.ACOUSTIC_DETECTIONS: _detections("acoustic"),
    Metric.CAMERA_TRAP_DETECTIONS: _detections("camera_trap"),
    Metric.CAMERA_IMAGES: _mart(*_CAMERAS, "SUM(m.image_count)"),
    Metric.BLANK_IMAGE_RATE: _mart(
        *_CAMERAS,
        _BLANK,
        (_BLANK, "AVG(CAST(m.blank_image_count AS DOUBLE) / NULLIF(m.image_count, 0))"),
    ),
}

# Counts and money must be equal to the last digit; the others are doubles, added in any order.
EXACT = frozenset(
    {
        Metric.PATROLLED_ZONE_HOURS,
        Metric.DEFORESTATION_ALERTS,
        Metric.CONFIRMED_ALERTS,
        Metric.INCIDENTS,
        Metric.RESOLVED_INCIDENTS,
        Metric.INFRACTION_NOTICES,
        Metric.FINES_BRL,
        Metric.SPECIES_RICHNESS,
        Metric.ACOUSTIC_DETECTIONS,
        Metric.CAMERA_TRAP_DETECTIONS,
        Metric.CAMERA_IMAGES,
    }
)

_ZONES = f"LEFT JOIN {GOLD}_shared.dim_bioguardia_zones z ON z.zone_id = m.zone_id"
_SPECIES = f"LEFT JOIN {GOLD}_shared.dim_bioguardia_species s ON s.species_id = m.species_id"
_INCIDENTS = (
    f"LEFT JOIN {GOLD}_operations.mart_bioguardia_incident_lifecycle i"
    " ON i.incident_id = m.incident_id"
)
# The column, and the join it needs.
COLUMNS: dict[Dimension, tuple[str, str]] = {
    Dimension.ZONE_CODE: ("z.zone_code", _ZONES),
    Dimension.ZONE_TYPE: ("z.zone_type", _ZONES),
    Dimension.RESERVE_NAME: ("z.reserve_name", _ZONES),
    Dimension.UF: ("z.uf", _ZONES),
    Dimension.SPECIES_NAME: ("s.scientific_name", _SPECIES),
    Dimension.TAXON_GROUP: ("s.taxon_group", _SPECIES),
    Dimension.ALERT_SENSOR: ("m.sensor", ""),
    # An incident metric has these itself; an alert gets them from the incident it opened.
    Dimension.INCIDENT_SEVERITY: ("i.severity", _INCIDENTS),
    Dimension.INCIDENT_TYPE: ("i.incident_type", _INCIDENTS),
    Dimension.INFRACTION_TYPE: ("m.infraction_type", ""),
    Dimension.DETECTION_METHOD: ("m.method", ""),
}


def reference_sql(
    metric: Metric,
    grain: Grain,
    dimensions: Sequence[Dimension],
    first: dt.date,
    last: dt.date,
    *,
    wrong: bool = False,
) -> str:
    """One row per period and group: the period, the dimensions, then the value.

    `whole_range` has no period, and without dimensions no GROUP BY: one row.
    """
    reference = REFERENCES[metric]
    sql = reference.sql
    if wrong:
        assert reference.wrong is not None and reference.wrong[0] in sql, metric
        sql = sql.replace(*reference.wrong)
    whole = grain is Grain.WHOLE_RANGE
    period = [] if whole else [f"date_trunc('{grain}', {reference.time})"]
    keys = period + [COLUMNS[dimension][0] for dimension in dimensions]
    groups = keys + (["z.zone_id"] if Dimension.ZONE_CODE in dimensions else [])
    return sql.format(
        period="".join(f"{item}, " for item in period),
        keys="".join(f"{item}, " for item in keys),
        groups=f"GROUP BY {', '.join(groups)}" if groups else "",
        joins=" ".join(dict.fromkeys(COLUMNS[dimension][1] for dimension in dimensions)),
        range=f"{reference.time} >= timestamp '{first} 00:00:00'"
        f" AND {reference.time} < timestamp '{last + dt.timedelta(days=1)} 00:00:00'",
    )


Row = tuple[tuple[str | None, ...], float | None]


def reference_rows(metric: Metric, grain: Grain, rows: Sequence[Sequence]) -> list[Row]:
    """The reference's rows as an answer writes them, in a fixed order."""

    def text(value: object) -> str | None:
        if isinstance(value, dt.date):
            exact = value.isoformat()
            return exact if grain is Grain.HOUR else exact[:10]
        return None if value is None else str(value)

    return _sorted(
        (tuple(map(text, row[:-1])), None if row[-1] is None else float(row[-1])) for row in rows
    )


def answer_rows(answer: dict, dimensions: Sequence[Dimension]) -> list[Row]:
    """The rows of a `query_metric` answer: the period, `dimensions` in this order, the value."""
    columns = answer["columns"]
    whole = answer["grain"] == Grain.WHOLE_RANGE
    keys = [*([] if whole else [f"metric_time__{answer['grain']}"]), *dimensions]
    assert sorted(columns) == sorted([*keys, answer["metric"]])
    order = [columns.index(key) for key in keys]
    value = columns.index(answer["metric"])
    return _sorted((tuple(row[i] for i in order), row[value]) for row in answer["rows"])


def _sorted(rows) -> list[Row]:
    return sorted(rows, key=lambda row: [(key is None, key or "") for key in row[0]])


def same(metric: Metric, found: list[Row], expected: list[Row]) -> bool:
    """Equal groups with equal values: to the last digit for `EXACT`, else to 1e-9 relative."""
    if [keys for keys, _ in found] != [keys for keys, _ in expected]:
        return False
    tolerance = 0 if metric in EXACT else 1e-9
    return all(
        a == b or (a is not None and b is not None and abs(a - b) <= tolerance * abs(b))
        for (_, a), (_, b) in zip(found, expected, strict=True)
    )
