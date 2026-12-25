"""A tiny synthetic BioGuardia Gold in DuckDB, laid out like `iceberg_readonly` on Trino.

Column names and types follow the `column_types` tests of ODP's marts (ODP main e9ef000),
so MetricFlow's SQL runs unchanged. The rows are invented for the GMM-5 proof: zones
Z1 and Z2 are in reserve R-A, Z3 in R-B, and zone `unknown` has no dimension row.
GMM-13 added the marts of the other v0.1 metrics; `fixtures/reference.py` has their SQL.
The proof period is 2026-11-30 (Monday) to 2026-12-13 23:59:59; each mart has rows
on both sides of it. Zone Z4 exists and has no row in any mart.
"""

from __future__ import annotations

import datetime as dt

import duckdb

CATALOG = "iceberg_readonly"
# Two days after the last export: the data is as old as it may be without being stale.
TODAY = dt.date(2026, 12, 16)
FIRST_EXPORT, LAST_EXPORT = dt.date(2026, 11, 25), dt.date(2026, 12, 14)
# 2 December still has a patrol row, from another day's export. 8 December is missing in the
# finance export only, which no BioGuardia mart behind a metric reads.
FAILED_EXPORTS = {
    "bioguardia_ops": (dt.date(2026, 12, 2), dt.date(2026, 12, 5), dt.date(2026, 12, 6)),
    "bioguardia_finance": (dt.date(2026, 12, 8),),
}


def _export_days() -> list[tuple]:
    days = [
        FIRST_EXPORT + dt.timedelta(days=n) for n in range((LAST_EXPORT - FIRST_EXPORT).days + 1)
    ]
    return [
        (source, day, False, None, None, 0, 0)
        if day in failed
        else (source, day, True, 1, 20, 20, 1000)
        for source, failed in FAILED_EXPORTS.items()
        for day in days
    ]


def _survival() -> list[tuple]:
    """Lots per zone, species and planting month, at each check; None is not checked yet."""
    lots = [
        ("Z1", "sp1", "2025-10-01", 100, (90, 80, 60)),
        ("Z2", "sp2", "2025-10-01", 300, (240, 150, 90)),
        ("Z1", "sp2", "2026-08-01", 200, (190, 100, None)),
        ("Z3", "sp1", "2026-08-01", 50, (45, 40, None)),
        ("Z2", "sp3", "2026-11-01", 400, (200, None, None)),
        ("Z3", "sp2", "2026-12-01", 80, (None, None, None)),
    ]
    return [
        (zone, species, month, day, 1, planted, int(alive is not None))
        + ((0, None, None) if alive is None else (planted, alive, 100 * alive / planted))
        for zone, species, month, planted, checks in lots
        for day, alive in zip((30, 90, 365), checks, strict=True)
    ]


TABLES: dict[str, tuple[str, list[tuple]]] = {
    "bioguardia_shared.dim_bioguardia_zones": (
        "zone_id VARCHAR, zone_code VARCHAR, zone_type VARCHAR, area_ha DECIMAL(12, 2),"
        " elevation_m BIGINT, fire_risk_class VARCHAR, reserve_id VARCHAR, reserve_name VARCHAR,"
        " reserve_category VARCHAR, uf VARCHAR, reserve_municipality_code BIGINT,"
        " reserve_municipality_name VARCHAR, protection_tier BIGINT",
        [
            ("Z1", "Z1", "core", 100.0, 120, "low", "RA", "R-A", "park", "PA", 1, "M1", 1),
            ("Z2", "Z2", "buffer", 80.0, 90, "high", "RA", "R-A", "park", "PA", 1, "M1", 2),
            ("Z3", "Z3", "core", 50.0, 300, "low", "RB", "R-B", "reserve", "AM", 2, "M2", 1),
            ("Z4", "Z4", "buffer", 20.0, 10, "low", "RC", "Estação C", "park", "BA", 3, "M3", 1),
        ],
    ),
    "bioguardia_shared.mart_bioguardia_export_days": (
        "source_id VARCHAR, export_date DATE, drop_landed BOOLEAN, export_version BIGINT,"
        " tables_in_drop BIGINT, tables_landed BIGINT, rows_landed BIGINT",
        _export_days(),
    ),
    # Species sp3 has no row, as an orphan species id in Gold.
    "bioguardia_shared.dim_bioguardia_species": (
        "species_id VARCHAR, scientific_name VARCHAR, taxon_group VARCHAR",
        [("sp1", "Coriodon sulina", "bird"), ("sp2", "Bryops serrana", "mammal")],
    ),
    "bioguardia_operations.mart_bioguardia_patrol_coverage": (
        "zone_id VARCHAR, hour_start TIMESTAMP, event_day DATE, patrol_count BIGINT,"
        " fix_count BIGINT, patrol_minutes DOUBLE",
        [
            ("Z1", "2026-11-29 23:00:00", "2026-11-29", 1, 9, 100.0),
            ("Z1", "2026-12-01 08:00:00", "2026-12-01", 1, 3, 30.0),
            ("Z2", "2026-12-01 08:00:00", "2026-12-01", 1, 2, 15.5),
            ("Z3", "2026-12-01 09:00:00", "2026-12-01", 2, 6, 60.0),
            ("unknown", "2026-12-02 10:00:00", "2026-12-02", 1, 1, 5.0),
            # After midnight on the last day: MetricFlow drops it unless grouped by hour.
            ("Z3", "2026-12-13 05:00:00", "2026-12-13", 1, 2, 7.0),
            ("Z1", "2026-12-14 00:00:00", "2026-12-14", 1, 9, 200.0),
        ],
    ),
    "bioguardia_biodiversity.mart_bioguardia_camera_occupancy": (
        "zone_id VARCHAR, week_start DATE, species_id VARCHAR, camera_days_detected BIGINT,"
        " camera_days_active BIGINT, naive_occupancy DOUBLE",
        [
            ("Z1", "2026-11-23", "sp1", 6, 7, 6 / 7),
            ("Z1", "2026-11-30", "sp1", 2, 7, 2 / 7),
            ("Z2", "2026-11-30", "sp1", 1, 7, 1 / 7),
            ("Z1", "2026-11-30", "sp2", 0, 7, 0.0),
            ("Z2", "2026-11-30", "sp2", 3, 7, 3 / 7),
            ("Z1", "2026-12-07", "sp1", 7, 7, 1.0),
            ("Z2", "2026-12-07", "sp1", 0, 0, None),
            ("Z1", "2026-12-07", "sp2", 1, 7, 1 / 7),
            ("Z2", "2026-12-07", "sp2", 0, 0, None),
            ("Z3", "2026-12-07", "sp3", 0, 0, None),
            ("Z1", "2026-12-14", "sp1", 5, 5, 1.0),
        ],
    ),
    "bioguardia_biodiversity.mart_bioguardia_zone_diversity": (
        "zone_id VARCHAR, week_start DATE, method VARCHAR, species_richness BIGINT,"
        " detection_count BIGINT, shannon_index DOUBLE, days_landed BIGINT",
        [
            ("Z1", "2026-11-23", "acoustic", 4, 40, 7.7, 7),
            ("Z1", "2026-11-30", "acoustic", 3, 30, 1.2, 7),
            ("Z1", "2026-11-30", "camera", 2, 10, 0.8, 7),
            ("Z2", "2026-11-30", "acoustic", 5, 50, 2.0, 7),
            ("Z1", "2026-12-07", "acoustic", 4, 20, 1.5, 7),
            ("Z2", "2026-12-07", "camera", 0, 0, None, 7),
            ("Z3", "2026-12-07", "acoustic", 2, 12, 0.9, 7),
            ("Z1", "2026-12-14", "acoustic", 4, 40, 9.9, 7),
        ],
    ),
    "bioguardia_biodiversity.mart_bioguardia_species_activity": (
        "zone_id VARCHAR, week_start DATE, method VARCHAR, species_id VARCHAR,"
        " detection_count BIGINT, individual_count BIGINT, device_count BIGINT,"
        " active_days BIGINT",
        [
            ("Z1", "2026-11-23", "acoustic", "sp1", 900, None, 1, 7),
            ("Z1", "2026-11-30", "acoustic", "sp1", 40, None, 1, 7),
            ("Z1", "2026-11-30", "camera_trap", "sp1", 3, 4, 1, 2),
            ("Z2", "2026-11-30", "acoustic", "sp1", 25, None, 1, 5),
            ("Z2", "2026-11-30", "camera_trap", "sp2", 8, 9, 1, 3),
            ("unknown", "2026-11-30", "acoustic", "sp3", 2, None, 1, 1),
            ("Z1", "2026-12-07", "acoustic", "sp2", 11, None, 1, 4),
            ("Z3", "2026-12-07", "camera_trap", "sp1", 6, 6, 1, 6),
            ("Z1", "2026-12-14", "camera_trap", "sp2", 700, 800, 1, 1),
        ],
    ),
    "bioguardia_biodiversity.mart_bioguardia_camera_effort": (
        "zone_id VARCHAR, week_start DATE, camera_days_active BIGINT, cameras_active BIGINT,"
        " image_count BIGINT, blank_image_count BIGINT, days_landed BIGINT",
        [
            ("Z1", "2026-11-23", 7, 1, 1000, 1000, 7),
            ("Z1", "2026-11-30", 7, 1, 40, 10, 7),
            ("Z2", "2026-11-30", 7, 1, 200, 150, 7),
            ("unknown", "2026-11-30", 1, 1, 5, 5, 7),
            ("Z1", "2026-12-07", 7, 1, 60, 45, 7),
            ("Z3", "2026-12-07", 6, 1, 10, 0, 7),
            ("Z1", "2026-12-14", 1, 1, 500, 0, 1),
        ],
    ),
    # Alert A3 opened no incident, A4 is pending and A5 names an incident that is not in Gold.
    "bioguardia_operations.mart_bioguardia_alert_response": (
        "alert_id VARCHAR, detected_on DATE, sensor VARCHAR, zone_id VARCHAR,"
        " validation_status VARCHAR, incident_id VARCHAR, days_to_validation BIGINT",
        [
            ("A1", "2026-11-02", "optical", "Z1", "confirmed", "I1", 4),
            ("A2", "2026-11-20", "radar", "Z2", "confirmed", "I2", 11),
            ("A3", "2026-11-30", "optical", "Z1", "false_positive", None, 6),
            ("A4", "2026-12-04", "radar", "Z3", "pending", None, None),
            ("A5", "2026-12-04", "optical", "unknown", "confirmed", "I9", 3),
            ("A6", "2026-12-13", "optical", "Z2", "confirmed", "I4", 1),
        ],
    ),
    # Incident I5 has a report time that did not parse, so it is in no period.
    "bioguardia_operations.mart_bioguardia_incident_lifecycle": (
        "incident_id VARCHAR, zone_id VARCHAR, incident_type VARCHAR, severity BIGINT,"
        " reported_day DATE, status VARCHAR, is_resolved BOOLEAN, hours_to_resolution DOUBLE,"
        " hours_to_current_status DOUBLE",
        [
            ("I1", "Z1", "illegal_logging", 3, "2026-11-06", "closed", True, 700.5, 700.5),
            ("I2", "Z2", "wildfire", 5, "2026-12-01", "dismissed", True, 20.0, 20.0),
            ("I3", "Z1", "poaching", 1, "2026-12-02", "verified", False, None, 5.0),
            ("I4", "Z3", "illegal_logging", 3, "2026-12-13", "closed", True, 1.25, 1.25),
            ("I5", "Z3", "road_kill", 2, None, "reported", False, None, None),
            ("I6", "unknown", "unknown", 2, "2026-12-13", "reported", False, None, 0.0),
        ],
    ),
    "bioguardia_operations.mart_bioguardia_enforcement_outcomes": (
        "reserve_id VARCHAR, issued_month DATE, infraction_type VARCHAR, offender_type VARCHAR,"
        " status VARCHAR, notices BIGINT, fine_amount_brl DECIMAL(38, 2)",
        [
            ("RA", "2026-11-01", "illegal_logging", "company", "paid", 2, "1500000.10"),
            ("RA", "2026-11-01", "poaching", "individual", "issued", 1, "900.05"),
            ("RB", "2026-12-01", "illegal_logging", "individual", "issued", 3, "12000.33"),
            ("unknown", "2026-12-01", "unknown", "individual", "issued", 1, "-10.00"),
        ],
    ),
    "bioguardia_restoration.mart_bioguardia_planting_survival": (
        "zone_id VARCHAR, species_id VARCHAR, planted_month DATE, check_day INTEGER,"
        " lots_planted BIGINT, seedlings_planted BIGINT, lots_checked BIGINT,"
        " seedlings_checked BIGINT, surviving_seedlings DECIMAL(38, 4), survival_pct DOUBLE",
        _survival(),
    ),
    "bioguardia_restoration.mart_bioguardia_carbon_stock": (
        "zone_id VARCHAR, month_start DATE, surveys BIGINT, survey_drop_landed BOOLEAN,"
        " agb_carbon_density_mg_ha DOUBLE, soil_samples BIGINT, soil_samples_measured BIGINT,"
        " soil_carbon_density_mg_ha DOUBLE, total_carbon_density_mg_ha DOUBLE,"
        " zone_area_ha DECIMAL(12, 2), agb_carbon_stock_mg DOUBLE, soil_carbon_stock_mg DOUBLE,"
        " total_carbon_stock_mg DOUBLE",
        [
            ("Z1", "2026-10-01", 1, True, 1, 1, 1, 1, 2, 100.0, 450.0, 450.0, 900.0),
            ("Z1", "2026-11-01", 1, True, 1, 1, 1, 1, 2, 100.0, 50.0, 50.0, 100.0),
            ("Z1", "2026-12-01", 1, True, 1, 1, 1, 1, 2, 100.0, 55.0, 55.0, 110.0),
            ("Z2", "2026-11-01", 1, True, 1, 1, 1, 1, 2, 80.0, 25.0, 25.0, 50.0),
            ("Z3", "2026-12-01", 1, True, 1, 1, 1, 1, 2, 50.0, 35.0, 35.0, 70.0),
            ("Z3", "2027-01-01", 1, True, 1, 1, 1, 1, 2, 50.0, 500.0, 499.0, 999.0),
        ],
    ),
}


def build() -> duckdb.DuckDBPyConnection:
    """An in-memory DuckDB whose catalog `iceberg_readonly` holds the fixture tables."""
    conn = duckdb.connect()
    conn.execute(f"ATTACH ':memory:' AS {CATALOG}")
    for name, (columns, rows) in TABLES.items():
        schema, table = name.split(".")
        conn.execute(f"CREATE SCHEMA IF NOT EXISTS {CATALOG}.{schema}")
        conn.execute(f"CREATE TABLE {CATALOG}.{schema}.{table} ({columns})")
        placeholders = ", ".join("?" * len(rows[0]))
        conn.executemany(f"INSERT INTO {CATALOG}.{schema}.{table} VALUES ({placeholders})", rows)
    return conn
