"""A tiny synthetic BioGuardia Gold in DuckDB, laid out like `iceberg_readonly` on Trino.

Column names and types follow the `column_types` tests of ODP's marts (ODP main e9ef000),
so MetricFlow's SQL runs unchanged. The rows are invented for the GMM-5 proof: zones
Z1 and Z2 are in reserve R-A, Z3 in R-B, and zone `unknown` has no dimension row.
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
