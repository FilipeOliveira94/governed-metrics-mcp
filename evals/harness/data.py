"""Where a run gets its data: the committed sample for a dry run, Trino for a full one.

Both arms of a run read the same build, and the server's clock is the day of the questions.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import functools
import json
import os
import pathlib
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

import duckdb
import trino
from check_answers import snapshot_sql

from governed_metrics_mcp.__main__ import (
    DEFAULT_TRINO_DIR,
    MANIFEST_DIR_VARIABLE,
    TRINO_DIR_VARIABLE,
)
from governed_metrics_mcp.sample import SAMPLE_DIR, TABLES, load_tables, read_info, sample_catalog
from governed_metrics_mcp.semantic.catalog import Catalog, load_catalog
from governed_metrics_mcp.semantic.engine import Dialect
from governed_metrics_mcp.semantic.manifest import READ_CATALOG
from governed_metrics_mcp.server.context import RunSql, ServerContext
from governed_metrics_mcp.server.warehouse import (
    check_credentials,
    connect_readonly,
    duckdb_runner,
    trino_runner,
)
from harness.arms import Arm, BaselineArm, Column, GoldTable, GovernedArm, gold_only
from harness.record import Arm as ArmName
from harness.record import RunError, keep_out

ROOT = pathlib.Path(__file__).parents[2]
# DuckDB's own failures. Every other error of its is about the SQL it was given.
_DUCKDB_FAILURES = (
    duckdb.InternalException,
    duckdb.IOException,
    duckdb.FatalException,
    duckdb.ConnectionException,
)
# Trino's limits for one query, which it does not call user errors.
_TRINO_QUERY_LIMITS = {
    "EXCEEDED_LOCAL_MEMORY_LIMIT",
    "EXCEEDED_GLOBAL_MEMORY_LIMIT",
    "EXCEEDED_CPU_LIMIT",
    "EXCEEDED_SCAN_LIMIT",
}
# What it does call user errors, although somebody else stopped or turned down the query.
_TRINO_STOPPED = {"ADMINISTRATIVELY_KILLED", "QUERY_REJECTED", "USER_CANCELED"}


@contextlib.asynccontextmanager
async def sample_arms(
    data: Mapping[str, Any], audit: pathlib.Path
) -> AsyncIterator[tuple[Catalog, dict[ArmName, Arm]]]:
    info = read_info(SAMPLE_DIR)
    catalog = sample_catalog(SAMPLE_DIR)
    _check_build(data, catalog)
    conn = load_tables(SAMPLE_DIR, info)
    names = [name for name in data["build"]["snapshots"] if name.split(".")[1] in TABLES]
    columns = conn.execute(_columns_sql("information_schema", names)).fetchall()
    baseline = BaselineArm(
        lambda named: duckdb_runner(named(conn)),
        Dialect.DUCKDB.value,
        _tables(names, columns, SAMPLE_DIR),
        _duckdb_mistake,
    )
    context = ServerContext(catalog, Dialect.DUCKDB, duckdb_runner(conn), _clock(data))
    async with GovernedArm.open(context, audit) as governed:
        yield catalog, {ArmName.GOVERNED: governed, ArmName.BASELINE: baseline}


@contextlib.asynccontextmanager
async def trino_arms(
    data: Mapping[str, Any], audit: pathlib.Path
) -> AsyncIterator[tuple[Catalog, dict[ArmName, Arm]]]:
    manifests = pathlib.Path(os.environ.get(MANIFEST_DIR_VARIABLE) or ROOT / ".artifacts/latest")
    secrets = pathlib.Path(os.environ.get(TRINO_DIR_VARIABLE) or DEFAULT_TRINO_DIR).expanduser()
    catalog = load_catalog(manifests)
    _check_build(data, catalog)
    check_credentials(secrets)
    keep_out((secrets / "password").read_text().strip())
    connect = functools.partial(connect_readonly, secrets)
    run = trino_runner(connect)
    _check_snapshots(data, run)
    names = list(data["build"]["snapshots"])
    columns = run(_columns_sql(f"{READ_CATALOG}.information_schema", names))
    baseline = BaselineArm(
        lambda named: trino_runner(lambda: named(connect())),
        Dialect.TRINO.value,
        _tables(names, columns, manifests),
        _trino_mistake,
    )
    context = ServerContext(catalog, Dialect.TRINO, run, _clock(data))
    async with GovernedArm.open(context, audit) as governed:
        yield catalog, {ArmName.GOVERNED: governed, ArmName.BASELINE: baseline}


def _clock(data: Mapping[str, Any]) -> Any:
    today: dt.date = data["reference_date"]
    return lambda: today


def _check_build(data: Mapping[str, Any], catalog: Catalog) -> None:
    expected = data["build"]["run_prefix"].removeprefix("runs/").strip("/")
    if catalog.build.id != expected:
        raise RunError(f"the data is build {catalog.build.id}, and the answers are for {expected}")


def _check_snapshots(data: Mapping[str, Any], run: RunSql) -> None:
    """A table can be rebuilt without a new manifest."""
    changed = [
        name
        for name, snapshot in data["build"]["snapshots"].items()
        if [tuple(row) for row in run(snapshot_sql(name))] != [(str(snapshot),)]
    ]
    if changed:
        raise RunError(f"not the tables the answers were read from: {', '.join(changed)}")


def _columns_sql(schema: str, names: Sequence[str]) -> str:
    """Each name is from `questions.yaml`, checked there against the names of Gold tables."""
    wanted = ", ".join(f"'{name}'" for name in names)
    return (
        "select table_schema || '.' || table_name, column_name, data_type "  # noqa: S608
        f"from {schema}.columns where table_catalog = '{READ_CATALOG}' "
        f"and table_schema || '.' || table_name in ({wanted}) order by ordinal_position"
    )


def _tables(
    names: Sequence[str], columns: Sequence[Sequence[Any]], manifests: pathlib.Path
) -> list[GoldTable]:
    """The database's own columns and types, with the descriptions of ODP's dbt project."""
    nodes = {
        f"{node.get('schema')}.{node.get('alias') or node['name']}": node
        for node in json.loads((manifests / "manifest.json").read_bytes())["nodes"].values()
        if node.get("resource_type") == "model"
    }
    found = []
    for name in names:
        node = nodes.get(name, {})
        about = node.get("columns") or {}
        listed = tuple(
            Column(column, type_, gold_only((about.get(column) or {}).get("description") or ""))
            for table, column, type_ in columns
            if table == name
        )
        if not listed:
            raise RunError(f"{name} has no columns")
        found.append(GoldTable(name, listed, gold_only(node.get("description") or "")))
    return found


def _duckdb_mistake(error: Exception) -> str | None:
    if isinstance(error, duckdb.Error) and not isinstance(error, _DUCKDB_FAILURES):
        return str(error)
    return None


def _trino_mistake(error: Exception) -> str | None:
    if not isinstance(error, trino.exceptions.TrinoQueryError):
        return None
    of_the_query = error.error_type == "USER_ERROR" and error.error_name not in _TRINO_STOPPED
    if of_the_query or error.error_name in _TRINO_QUERY_LIMITS:
        return f"{error.error_name}: {error.message}"
    # A full queue, a cluster out of memory: another moment would have given another answer.
    return None
