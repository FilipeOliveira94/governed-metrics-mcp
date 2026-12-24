"""Write `sample/` from BioGuardia Gold: the data behind `make demo`.

Run: `make export-sample`, with the ODP stack up. It only reads, as `governed-metrics-mcp` through
`iceberg_readonly`, and every query has the server's time and scan limits. Each refusal comes
before anything is written, so the old sample stays.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import os
import pathlib
import sys
import tempfile
from collections.abc import Mapping, Sequence
from typing import Any

import trino

from governed_metrics_mcp.__main__ import DEFAULT_TRINO_DIR, TRINO_DIR_VARIABLE
from governed_metrics_mcp.policy.allowlist import Dimension
from governed_metrics_mcp.policy.freshness import DayRange
from governed_metrics_mcp.policy.limits import LIMITS, LimitHit
from governed_metrics_mcp.policy.prepare import EXPORT_SOURCE
from governed_metrics_mcp.sample import (
    SAMPLE_DIR,
    SAMPLE_FILE,
    TABLES,
    SampleError,
    sample_context,
    table_file,
)
from governed_metrics_mcp.semantic.catalog import load_catalog
from governed_metrics_mcp.semantic.manifest import READ_CATALOG, ManifestError
from governed_metrics_mcp.semantic.published import (
    MANIFEST_FILE,
    RUN_FILE,
    SEMANTIC_MANIFEST_FILE,
    read_published,
    read_run,
)
from governed_metrics_mcp.server.context import RunSql
from governed_metrics_mcp.server.warehouse import (
    CredentialsError,
    check_credentials,
    connect_readonly,
    trino_runner,
)

# Set at planning (GMM-14). Over it, the export refuses: a larger folder is Filipe's decision.
MAX_BYTES = 2_000_000
# What `semantic/lineage.py` reads of a node. The rest of ODP's 4 MB manifest stays out.
NODE_FIELDS = ("resource_type", "database", "schema", "name", "alias")
TEST_FIELDS = (*NODE_FIELDS, "column_name", "attached_node", "test_metadata", "config")
_DAY = dt.timedelta(days=1)
_WEEK = dt.timedelta(days=7)
# The survival metrics cover this many days of planting months in one request at most.
_PLANTING_DAYS = dt.timedelta(days=1830)


def pick_weeks(landed: Mapping[dt.date, bool]) -> tuple[DayRange, DayRange]:
    """The latest two whole weeks, Monday to Sunday, that can be compared: last week, this week.

    Every day of this week must be loaded, and the day after it, which brings the last evening's
    night patrols: a missing one would look like a fall in coverage. A day missing from last week
    can only hide a fall.
    """
    first, last = min(landed, default=dt.date.max), max(landed, default=dt.date.min)
    monday = last - _DAY * last.weekday() if landed else first
    while monday - _WEEK >= first:
        if all(landed.get(monday + _DAY * n, False) for n in range(8)):
            return DayRange(monday - _WEEK, monday - _DAY), DayRange(monday, monday + _DAY * 6)
        monday -= _WEEK
    raise SampleError("no two whole weeks in Gold have the days the demo needs")


def _relation(name: str, suffix: str = "") -> str:
    return f'{READ_CATALOG}.{TABLES[name].schema}."{name}{suffix}"'


def _snapshots(run_sql: RunSql) -> dict[str, tuple[Any, dt.datetime]]:
    """The Iceberg snapshot each table is at: its id and when it was written."""
    found = {}
    for name in TABLES:
        rows = run_sql(
            "SELECT snapshot_id, committed_at"  # noqa: S608
            f" FROM {_relation(name, '$snapshots')} ORDER BY committed_at DESC LIMIT 1"
        )
        if not rows:
            raise SampleError(f"{name} has no snapshot")
        found[name] = tuple(rows[0])
    return found


def _export_days(run_sql: RunSql) -> dict[dt.date, bool]:
    rows = run_sql(
        "SELECT export_date, drop_landed"  # noqa: S608
        f" FROM {_relation('mart_bioguardia_export_days')} WHERE source_id = '{EXPORT_SOURCE}'"
    )
    return {day: bool(landed) for day, landed in rows}


def table_sql(name: str, days: DayRange) -> str:
    """A table's columns and rows in the sample. The zone and species tables have no date."""
    where = {
        "mart_bioguardia_patrol_coverage": f" WHERE hour_start >= timestamp '{days.first} 00:00:00'"
        f" AND hour_start < timestamp '{days.last + _DAY} 00:00:00'",
        # From the first of the month: an answer always covers whole planting months.
        "mart_bioguardia_planting_survival": " WHERE planted_month BETWEEN"
        f" date '{(days.last - _PLANTING_DAYS).replace(day=1)}' AND date '{days.last}'",
        "mart_bioguardia_export_days": f" WHERE source_id = '{EXPORT_SOURCE}'"
        f" AND export_date BETWEEN date '{days.first}' AND date '{days.last}'",
    }.get(name, "")
    table = TABLES[name]
    return (
        f"SELECT {', '.join(table.columns)} FROM {_relation(name)}{where}"  # noqa: S608
        f" ORDER BY {', '.join(table.key)}"
    )


def _csv(columns: Sequence[str], rows: Sequence[tuple]) -> bytes:
    """One line per row. A float keeps every digit, so a metric stays equal to Gold's."""
    text = io.StringIO(newline="")
    writer = csv.writer(text, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows(
        [value.isoformat() if isinstance(value, dt.date) else value for value in row]
        for row in rows
    )
    return text.getvalue().encode()


def cut_manifest(body: bytes) -> bytes:
    """ODP's `manifest.json` with only what the server reads, each node copied as published.

    That is the Gold models, what they read directly, and the tests that an id or a code of a
    sample table is unique: without the one on zone codes, the server refuses to answer by zone.
    """
    doc = json.loads(body)
    nodes, sources = doc["nodes"], doc["sources"]
    gold = {
        node_id
        for node_id, node in nodes.items()
        if node["resource_type"] == "model" and node["schema"].startswith("bioguardia_")
    }
    parents = {node_id: doc["parent_map"][node_id] for node_id in sorted(gold)}
    kept = gold.union(*parents.values())
    in_sample = {node_id for node_id in gold if nodes[node_id]["alias"] in TABLES}
    tests = {
        node_id
        for node_id, node in nodes.items()
        if node["resource_type"] == "test"
        and node.get("attached_node") in in_sample
        and (node.get("test_metadata") or {}).get("name") == "unique"
    }

    def cut(section: Mapping, ids: set[str], fields: Sequence[str]) -> dict:
        return {
            node_id: {
                field: section[node_id][field] for field in fields if field in section[node_id]
            }
            for node_id in sorted(ids & section.keys())
        }

    return _json(
        {
            "nodes": cut(nodes, kept, NODE_FIELDS) | cut(nodes, tests, TEST_FIELDS),
            "sources": cut(sources, kept, NODE_FIELDS),
            "parent_map": parents,
        }
    )


def _json(doc: object) -> bytes:
    return (json.dumps(doc, indent=1, ensure_ascii=False) + "\n").encode()


def _sha256(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def _manifest_files(directory: pathlib.Path) -> dict[str, bytes]:
    """The three published files, with `run.json` naming the hash of the cut `manifest.json`."""
    run = read_run(directory)
    files = {
        MANIFEST_FILE: cut_manifest(read_published(directory, run, MANIFEST_FILE)),
        SEMANTIC_MANIFEST_FILE: read_published(directory, run, SEMANTIC_MANIFEST_FILE),
    }
    doc = json.loads((directory / RUN_FILE).read_bytes())
    doc["files"] = {
        name: {"sha256": _sha256(body), "bytes": len(body)} for name, body in files.items()
    }
    return files | {RUN_FILE: _json(doc)}


def _check(directory: pathlib.Path) -> None:
    """The server must accept the new sample, and answer by zone code."""
    context = sample_context(directory)
    if Dimension.ZONE_CODE in context.catalog.unchecked_names:
        raise SampleError(
            f"{MANIFEST_FILE} has no test that a zone code is one zone, or one that lets repeats"
            " through, so the demo's questions by zone would be refused"
        )


def export(run_sql: RunSql, manifests: pathlib.Path, destination: pathlib.Path) -> dict:
    """Replace the files of `destination` and return the new `sample.json`."""
    build = load_catalog(manifests).build
    before = _snapshots(run_sql)
    if newer := sorted(name for name, (_, at) in before.items() if at > build.published_at):
        raise SampleError(
            f"{', '.join(newer)} changed after build {build.id} was published: fetch the manifest"
            " of the build that wrote them"
        )
    landed = _export_days(run_sql)
    last_week, this_week = pick_weeks(landed)
    days = DayRange(last_week.first, max(day for day, loaded in landed.items() if loaded))
    rows = {name: run_sql(table_sql(name, days)) for name in TABLES}
    if _snapshots(run_sql) != before:
        raise SampleError("Gold changed during the export: run it again")

    files = {
        table_file(name): _csv(list(TABLES[name].columns), found) for name, found in rows.items()
    }
    files |= _manifest_files(manifests)
    info = {
        "build": build.id,
        "days": _dates(days),
        "last_week": _dates(last_week),
        "this_week": _dates(this_week),
        "tables": {
            name: {"rows": len(rows[name]), "sha256": _sha256(files[table_file(name)])}
            for name in TABLES
        },
        # `manifest.json` here is cut; this is the hash of the one ODP published.
        "published_manifest_sha256": read_run(manifests).sha256[MANIFEST_FILE],
    }
    files[SAMPLE_FILE] = _json(info)
    size = sum(map(len, files.values()))
    if size > MAX_BYTES:
        raise SampleError(f"the sample would be {size:,} bytes; the limit is {MAX_BYTES:,}")

    with tempfile.TemporaryDirectory() as scratch:
        new = pathlib.Path(scratch)
        for name, body in files.items():
            (new / name).write_bytes(body)
        _check(new)
    destination.mkdir(parents=True, exist_ok=True)
    for name, body in files.items():
        (destination / name).write_bytes(body)
    return info


def _dates(days: DayRange) -> dict[str, str]:
    return {"first": str(days.first), "last": str(days.last)}


def main(arguments: list[str]) -> int:
    if len(arguments) != 1:
        print("usage: export_sample.py <folder with the published manifest>", file=sys.stderr)
        return 2
    trino_dir = pathlib.Path(os.environ.get(TRINO_DIR_VARIABLE) or DEFAULT_TRINO_DIR).expanduser()
    try:
        check_credentials(trino_dir)
        run_sql = trino_runner(lambda: connect_readonly(trino_dir), LIMITS)
        info = export(run_sql, pathlib.Path(arguments[0]).expanduser(), SAMPLE_DIR)
    except LimitHit as hit:
        print(f"export-sample: a query passed the {hit.limit}", file=sys.stderr)
        return 1
    except (SampleError, ManifestError, CredentialsError, OSError, trino.exceptions.Error) as exc:
        print(f"export-sample: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(info, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
