"""GMM-11: an MCP client asks the real server for a metric, and it answers from the real Trino.

Runs `python -m governed_metrics_mcp` as an MCP client would, as the read-only
`governed-metrics-mcp` user on the BioGuardia Gold of the ODP-187 history (`fixtures/history.py`).
The numbers are compared with hand-written SQL. Never runs in CI.

Run: `uv run pytest -m integration -s tests/integration/test_query_metric_trino.py`
"""

from __future__ import annotations

import asyncio
import json
import os
import pathlib
import sys

import pytest
from fixtures.history import NO_VALUES, has_values
from fixtures.published import write_published
from mcp import Client, StdioServerParameters, stdio_client

from governed_metrics_mcp.__main__ import DEFAULT_TRINO_DIR
from governed_metrics_mcp.server.warehouse import connect_readonly

pytestmark = pytest.mark.integration

SECRETS_DIR = pathlib.Path(os.environ.get("GMM_TRINO_SECRETS_DIR", DEFAULT_TRINO_DIR)).expanduser()
GOLD = "iceberg_readonly.bioguardia"
PATROLS = f"{GOLD}_operations.mart_bioguardia_patrol_coverage"
ZONES = f"{GOLD}_shared.dim_bioguardia_zones"
EXPORT_DAYS = f"{GOLD}_shared.mart_bioguardia_export_days"
RESERVE = "zone__reserve_name"
FIRST, LAST = "2026-11-20", "2026-12-19"
FAILED = ("2026-11-23", "2026-11-25")
# The newest loaded day is LAST, and the next day's export brings the last evening's hours.
NOT_YET = "2026-12-20"
ARGUMENTS = {
    "metric": "bioguardia_patrol_minutes",
    "grain": "hour",
    "start_date": FIRST,
    "end_date": LAST,
}
IN_RANGE = (
    f"p.hour_start >= timestamp '{FIRST} 00:00:00'"
    f" AND p.hour_start < timestamp '{LAST} 00:00:00' + interval '1' day"
)


@pytest.fixture(scope="module")
def query():
    if not (SECRETS_DIR / "password").is_file():
        pytest.skip(f"no Trino credentials in {SECRETS_DIR}")

    def run(sql: str) -> list[tuple]:
        cursor = connect_readonly(SECRETS_DIR).cursor()
        cursor.execute(sql)
        return [tuple(row) for row in cursor.fetchall()]

    return run


@pytest.fixture(scope="module")
def reserves(query) -> list[str]:
    """Two reserves with patrols on the last day; the first has an accent in its name."""
    rows = query(
        f"SELECT z.reserve_name FROM {PATROLS} p JOIN {ZONES} z ON z.zone_id = p.zone_id"  # noqa: S608
        f" WHERE p.hour_start >= timestamp '{LAST} 00:00:00' AND {IN_RANGE}"
        " GROUP BY 1 HAVING sum(p.patrol_minutes) > 0 ORDER BY 1"
    )
    names = sorted((name for (name,) in rows if name), key=str.isascii)
    assert len(names) > 1 and not names[0].isascii(), NO_VALUES
    return names[:2]


@pytest.fixture(scope="module")
def reserve(reserves) -> str:
    return reserves[0]


@pytest.fixture(scope="module")
def ask(tmp_path_factory, query):
    folder = tmp_path_factory.mktemp("server")
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "governed_metrics_mcp"],
        env={
            "GOVERNED_METRICS_MANIFEST_DIR": str(write_published(folder)),
            "GOVERNED_METRICS_AUDIT_LOG": str(folder / "audit.jsonl"),
            "GOVERNED_METRICS_TRINO_DIR": str(SECRETS_DIR),
        },
    )

    def call(**changes) -> dict:
        async def session():
            async with asyncio.timeout(120), Client(stdio_client(params)) as client:
                return await client.call_tool("query_metric", ARGUMENTS | changes)

        result = asyncio.run(session())
        assert not result.is_error, result.content
        line = json.loads((folder / "audit.jsonl").read_text().splitlines()[-1])
        assert (line["tool"], line["outcome"]) == ("query_metric", "answered")
        print(f"{changes}: {len(result.structured_content['rows'])} rows, {line['duration_ms']} ms")
        return result.structured_content

    return call


def reserve_filter(operator: str, value: str) -> dict:
    return {"filters": [{"field": RESERVE, "operator": operator, "values": [value]}]}


def total(answer: dict) -> float:
    return sum(row[-1] for row in answer["rows"])


def test_the_as_of_day_and_the_gap_are_those_of_the_export_days(ask, query) -> None:
    found = ask()
    assert has_values(found["rows"]), NO_VALUES
    landed = dict(
        query(
            f"SELECT export_date, drop_landed FROM {EXPORT_DAYS}"  # noqa: S608
            " WHERE source_id = 'bioguardia_ops'"
        )
    )
    loaded = sorted(str(day) for day, ok in landed.items() if ok)

    # A failed day still has hours that another day's export brought, so an as-of read from the
    # metric's rows would call it complete.
    for failed in FAILED:
        assert failed not in loaded
        assert any(row[0].startswith(failed) for row in found["rows"])
    assert found["missing_days"] == [{"first": day, "last": day} for day in (*FAILED, NOT_YET)]
    assert found["as_of"] == LAST
    assert found["newest_day"] == loaded[-1]
    assert found["stale"] is True


def test_a_filter_with_an_accent_gives_the_numbers_of_hand_written_sql(ask, query, reserve) -> None:
    inside, outside = (ask(**reserve_filter(operator, reserve)) for operator in ("in", "not_in"))
    [(everything,)] = query(f"SELECT sum(p.patrol_minutes) FROM {PATROLS} p WHERE {IN_RANGE}")  # noqa: S608
    quoted = reserve.replace("'", "''")
    rows = query(
        f"SELECT p.hour_start, sum(p.patrol_minutes) FROM {PATROLS} p"  # noqa: S608
        f" JOIN {ZONES} z ON z.zone_id = p.zone_id"
        f" WHERE {IN_RANGE} AND z.reserve_name = '{quoted}' GROUP BY 1 ORDER BY 1"
    )

    assert inside["unknown_values"] == outside["unknown_values"] == []
    assert inside["columns"] == ["metric_time__hour", "bioguardia_patrol_minutes"]
    assert [row[0] for row in inside["rows"]] == [hour.isoformat() for hour, _ in rows]
    assert [row[1] for row in inside["rows"]] == pytest.approx([value for _, value in rows])
    assert total(inside) > 0 and total(outside) > 0
    assert total(inside) + total(outside) == pytest.approx(everything)


def test_a_reserve_without_its_accents_is_reported(ask, reserve) -> None:
    plain = reserve.encode("ascii", "ignore").decode()
    found = ask(**reserve_filter("in", plain))
    assert found["rows"] == []
    assert found["unknown_values"] == [{"field": RESERVE, "values": [plain]}]


def test_a_zone_code_is_one_zone_in_the_gold_behind_the_server(query) -> None:
    """The server reads in the manifest that ODP checks this. Only Gold says that it is so."""
    sql = f"SELECT count(*), count(DISTINCT zone_id), count(DISTINCT zone_code) FROM {ZONES}"  # noqa: S608
    [(rows, zones, codes)] = query(sql)
    assert rows == zones == codes > 0


def test_columns_are_named_right_when_the_request_orders_them_otherwise(
    ask, query, reserves
) -> None:
    # Two reserves, because at full scale every reserve by zone is more than 5,000 rows a day.
    filters = [{"field": RESERVE, "operator": "in", "values": reserves}]
    found = ask(start_date=LAST, dimensions=[RESERVE, "zone__zone_code"], filters=filters)
    # Pairs, because Gold built at full scale before ODP-200 has zone codes that repeat.
    zones = set(query(f"SELECT reserve_name, zone_code FROM {ZONES}"))  # noqa: S608

    rows = [dict(zip(found["columns"], row, strict=True)) for row in found["rows"]]
    assert {row[RESERVE] for row in rows} == set(reserves)
    assert {(row[RESERVE], row["zone__zone_code"]) for row in rows} <= zones
