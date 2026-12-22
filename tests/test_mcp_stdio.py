"""GMM-6, and GMM-5 P5: an MCP client gets one proof metric from the server over stdio.

The SDK's client starts `fixtures/stdio_server.py` as a subprocess and passes it only basic
variables such as PATH and HOME, so no key can reach it. The data is an in-memory DuckDB.
"""

from __future__ import annotations

import asyncio
import pathlib
import sys

import pytest
from mcp import Client, StdioServerParameters, stdio_client

TESTS_DIR = pathlib.Path(__file__).parent
TIMEOUT_S = 60

# Worked out by hand from the rows in `fixtures/gold_duckdb.py`; the same values as P3.
PROOF_ROWS = [
    {"metric_time": "2026-12-01T08:00:00", "value": 45.5},
    {"metric_time": "2026-12-01T09:00:00", "value": 60.0},
    {"metric_time": "2026-12-02T10:00:00", "value": 5.0},
    {"metric_time": "2026-12-13T05:00:00", "value": 7.0},
]


def with_client(use):
    """The result of `use(client)`, with the client connected to a new server subprocess."""
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "fixtures.stdio_server"],
        env={"PYTHONPATH": str(TESTS_DIR)},
    )

    async def session():
        async with asyncio.timeout(TIMEOUT_S), Client(stdio_client(params)) as client:
            return await use(client)

    return asyncio.run(session())


def query(**changes):
    arguments = {
        "metric": "bioguardia_patrol_minutes",
        "grain": "hour",
        "start_date": "2026-11-30",
        "end_date": "2026-12-13",
    } | changes
    return with_client(lambda client: client.call_tool("query_metric", arguments))


def test_the_only_tool_takes_enums_and_dates() -> None:
    tools = with_client(lambda client: client.list_tools()).tools

    assert [tool.name for tool in tools] == ["query_metric"]
    schema = tools[0].input_schema
    arguments = {
        name: schema["$defs"][prop["$ref"].rsplit("/", 1)[-1]] if "$ref" in prop else prop
        for name, prop in schema["properties"].items()
    }
    assert set(schema["required"]) == set(arguments)
    assert {name: (a["type"], a.get("enum"), a.get("format")) for name, a in arguments.items()} == {
        "metric": ("string", ["bioguardia_patrol_minutes"], None),
        "grain": ("string", ["hour"], None),
        "start_date": ("string", None, "date"),
        "end_date": ("string", None, "date"),
    }


@pytest.mark.parametrize(
    ("start", "end", "rows", "as_of"),
    [
        # as_of is the last hour with data, not the end of the range.
        ("2026-11-30", "2026-12-13", PROOF_ROWS, "2026-12-13T05:00:00"),
        # Data after the range does not move as_of.
        ("2026-12-01", "2026-12-05", PROOF_ROWS[:3], "2026-12-02T10:00:00"),
        # One day: end_date is included up to its last hour.
        ("2026-12-13", "2026-12-13", PROOF_ROWS[3:], "2026-12-13T05:00:00"),
    ],
    ids=["proof_period", "shorter_range", "single_day"],
)
def test_query_metric_returns_rows_and_as_of(start, end, rows, as_of) -> None:
    result = query(start_date=start, end_date=end)

    assert not result.is_error, result.content
    assert result.structured_content == {
        "metric": "bioguardia_patrol_minutes",
        "grain": "hour",
        "as_of": as_of,
        "rows": rows,
        "note": None,
    }


def test_a_range_without_data_says_so() -> None:
    result = query(start_date="2026-12-05", end_date="2026-12-06")

    assert not result.is_error, result.content
    assert result.structured_content["rows"] == []
    assert result.structured_content["as_of"] is None
    assert result.structured_content["note"] == "No data in this date range."


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"metric": "bioguardia_total_carbon_stock_mg"}, "bioguardia_patrol_minutes"),
        ({"grain": "day"}, "hour"),
        ({"start_date": "2026-12-01' OR 1=1 --"}, "start_date"),
        ({"start_date": "2026-12-14"}, "end_date is before start_date"),
    ],
    ids=["other_metric", "other_grain", "sql_in_a_date", "reversed_dates"],
)
def test_a_bad_request_is_refused_with_a_reason(changes, message) -> None:
    result = query(**changes)

    assert result.is_error
    assert result.structured_content is None
    assert message in result.content[0].text
