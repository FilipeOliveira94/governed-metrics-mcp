"""The same server on the committed sample: `python -m governed_metrics_mcp.sample`.

It needs no platform. `sample/` holds a few tables of synthetic BioGuardia Gold, written by
`scripts/export_sample.py`. This is an entry point of its own, so nothing can switch the Trino
server to sample data.
"""

from __future__ import annotations

import csv
import dataclasses
import datetime as dt
import hashlib
import json
import pathlib
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

import duckdb

from governed_metrics_mcp.__main__ import open_audit_log
from governed_metrics_mcp.policy.allowlist import Metric
from governed_metrics_mcp.policy.audit import AuditError
from governed_metrics_mcp.policy.freshness import DayRange
from governed_metrics_mcp.policy.limits import LIMITS, Limits
from governed_metrics_mcp.semantic.catalog import Catalog, load_catalog
from governed_metrics_mcp.semantic.engine import Dialect
from governed_metrics_mcp.semantic.manifest import READ_CATALOG, ManifestError
from governed_metrics_mcp.server.app import create_server
from governed_metrics_mcp.server.context import ServerContext
from governed_metrics_mcp.server.tools import TOOLS
from governed_metrics_mcp.server.warehouse import duckdb_runner

SAMPLE_DIR = pathlib.Path(__file__).parents[2] / "sample"
SAMPLE_FILE = "sample.json"


@dataclass(frozen=True)
class SampleTable:
    """A Gold table in the sample: only the columns that a served metric or dimension reads."""

    schema: str
    columns: Mapping[str, str]
    # One row per key. No key holds a person, an alert, an incident or a patrol (rule 3).
    key: tuple[str, ...]


TABLES: Mapping[str, SampleTable] = MappingProxyType(
    {
        "mart_bioguardia_patrol_coverage": SampleTable(
            "bioguardia_operations",
            {"zone_id": "VARCHAR", "hour_start": "TIMESTAMP", "patrol_minutes": "DOUBLE"},
            ("zone_id", "hour_start"),
        ),
        "mart_bioguardia_planting_survival": SampleTable(
            "bioguardia_restoration",
            {
                "zone_id": "VARCHAR",
                "species_id": "VARCHAR",
                "planted_month": "DATE",
                "check_day": "INTEGER",
                "seedlings_checked": "BIGINT",
                "surviving_seedlings": "DECIMAL(38, 4)",
            },
            ("zone_id", "species_id", "planted_month", "check_day"),
        ),
        "dim_bioguardia_zones": SampleTable(
            "bioguardia_shared",
            {
                "zone_id": "VARCHAR",
                "zone_code": "VARCHAR",
                "zone_type": "VARCHAR",
                "reserve_name": "VARCHAR",
                "uf": "VARCHAR",
            },
            ("zone_id",),
        ),
        "dim_bioguardia_species": SampleTable(
            "bioguardia_shared",
            {"species_id": "VARCHAR", "scientific_name": "VARCHAR", "taxon_group": "VARCHAR"},
            ("species_id",),
        ),
        "mart_bioguardia_export_days": SampleTable(
            "bioguardia_shared",
            {"source_id": "VARCHAR", "export_date": "DATE", "drop_landed": "BOOLEAN"},
            ("source_id", "export_date"),
        ),
    }
)
# The metrics that read only these tables. The policy refuses any other and lists these.
METRICS = (
    Metric.PATROL_MINUTES,
    Metric.PATROLLED_ZONE_HOURS,
    Metric.SURVIVAL_30D,
    Metric.SURVIVAL_90D,
    Metric.SURVIVAL_365D,
)


class SampleError(Exception):
    """The sample is missing, or is not what the export wrote."""


@dataclass(frozen=True)
class SampleInfo:
    """`sample.json`: what the sample holds and which weeks the demo compares."""

    build: str
    # The export days in the sample. Patrol rows start on the first one.
    days: DayRange
    last_week: DayRange
    this_week: DayRange
    rows: Mapping[str, int]
    sha256: Mapping[str, str]


def table_file(name: str) -> str:
    return f"{name}.csv"


def _day_range(value: Mapping[str, str]) -> DayRange:
    return DayRange(dt.date.fromisoformat(value["first"]), dt.date.fromisoformat(value["last"]))


def read_info(directory: pathlib.Path) -> SampleInfo:
    path = directory / SAMPLE_FILE
    try:
        doc = json.loads(path.read_bytes())
        return SampleInfo(
            build=doc["build"],
            days=_day_range(doc["days"]),
            last_week=_day_range(doc["last_week"]),
            this_week=_day_range(doc["this_week"]),
            rows={name: doc["tables"][name]["rows"] for name in TABLES},
            sha256={name: doc["tables"][name]["sha256"] for name in TABLES},
        )
    except OSError as exc:
        raise SampleError(f"cannot read {path}: {exc.strerror}") from exc
    except (ValueError, KeyError, TypeError) as exc:
        raise SampleError(f"{SAMPLE_FILE} is not valid: {type(exc).__name__}: {exc}") from exc


def _header(path: pathlib.Path) -> list[str]:
    with path.open(newline="", encoding="utf-8") as file:
        return next(csv.reader(file), [])


def load_tables(directory: pathlib.Path, info: SampleInfo) -> duckdb.DuckDBPyConnection:
    """An in-memory DuckDB laid out like `iceberg_readonly` on Trino, with the sample's tables."""
    conn = duckdb.connect()
    conn.execute(f"ATTACH ':memory:' AS {READ_CATALOG}")
    for name, table in TABLES.items():
        path = directory / table_file(name)
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError as exc:
            raise SampleError(f"cannot read {path}: {exc.strerror}") from exc
        if digest != info.sha256[name]:
            raise SampleError(f"{path.name} does not match its sha256 in {SAMPLE_FILE}")
        if _header(path) != list(table.columns):
            raise SampleError(f"{path.name} does not have the columns {', '.join(table.columns)}")
        relation = f"{READ_CATALOG}.{table.schema}.{name}"
        columns = ", ".join(f"{column} {type_}" for column, type_ in table.columns.items())
        conn.execute(f"CREATE SCHEMA IF NOT EXISTS {READ_CATALOG}.{table.schema}")
        conn.execute(f"CREATE TABLE {relation} ({columns}, PRIMARY KEY ({', '.join(table.key)}))")
        try:
            conn.execute(f"COPY {relation} FROM ? (FORMAT csv, HEADER true)", [str(path)])
        except duckdb.Error as exc:
            # The type alone: the text quotes the row.
            raise SampleError(f"{path.name} cannot be loaded: {type(exc).__name__}") from None
        [(rows,)] = conn.execute(f"SELECT count(*) FROM {relation}").fetchall()  # noqa: S608
        if rows != info.rows[name]:
            raise SampleError(f"{path.name} has {rows} rows, not {info.rows[name]}")
    # From here on the connection reads its own tables and nothing else on this machine.
    conn.execute("SET enable_external_access = false")
    conn.execute("SET lock_configuration = true")
    return conn


def sample_catalog(directory: pathlib.Path) -> Catalog:
    """The published definitions, with only the metrics whose tables are in the sample."""
    catalog = load_catalog(directory)
    metrics = {name: catalog.metrics[name] for name in METRICS}
    return dataclasses.replace(catalog, metrics=MappingProxyType(metrics))


def sample_context(directory: pathlib.Path = SAMPLE_DIR, limits: Limits = LIMITS) -> ServerContext:
    """What the tools need to answer from the sample. The clock is the real one, so they say that
    its data is old."""
    info = read_info(directory)
    catalog = sample_catalog(directory)
    if catalog.build.id != info.build:
        raise SampleError(f"{SAMPLE_FILE} and the manifest files are from different builds")
    conn = load_tables(directory, info)
    return ServerContext(catalog, Dialect.DUCKDB, duckdb_runner(conn, limits))


def main() -> int:
    try:
        context = sample_context()
        audit_log = open_audit_log()
    except (SampleError, ManifestError, AuditError) as exc:
        print(f"governed-metrics-mcp sample: not starting: {exc}", file=sys.stderr)
        return 2
    create_server(context, TOOLS, audit_log).run("stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
