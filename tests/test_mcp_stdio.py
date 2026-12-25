"""GMM-6, GMM-11 and GMM-5 P5: an MCP client gets a metric from the server over stdio.

The SDK's client starts `fixtures/stdio_server.py` as a subprocess and passes it only basic
variables such as PATH and HOME, so no key can reach it. The data is an in-memory DuckDB.
"""

from __future__ import annotations

import asyncio
import pathlib
import sys

import pytest
from fixtures.published import BUILD_ID, PUBLISHED_AT
from fixtures.query import ARGUMENTS, NAME
from mcp import Client, StdioServerParameters, stdio_client

from governed_metrics_mcp.policy.allowlist import Metric

TESTS_DIR = pathlib.Path(__file__).parent
TIMEOUT_S = 60


@pytest.fixture(scope="module")
def session():
    """The list of tools and one answer, from one server subprocess."""
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "fixtures.stdio_server"],
        env={"PYTHONPATH": str(TESTS_DIR)},
    )

    async def run():
        async with asyncio.timeout(TIMEOUT_S), Client(stdio_client(params)) as client:
            return await client.list_tools(), await client.call_tool(NAME, ARGUMENTS)

    return asyncio.run(run())


def test_query_metric_takes_names_dates_and_filters(session) -> None:
    [tool] = [tool for tool in session[0].tools if tool.name == NAME]
    schema = tool.input_schema

    assert schema["required"] == ["metric", "grain", "start_date", "end_date"]
    assert set(schema["properties"]) == {*schema["required"], "dimensions", "filters"}
    assert schema["$defs"]["Metric"]["enum"] == list(Metric)
    assert schema["additionalProperties"] is False


def test_the_description_says_what_not_in_counts(session) -> None:
    [tool] = [tool for tool in session[0].tools if tool.name == NAME]
    assert "`not_in` also counts rows whose value is unknown" in " ".join(tool.description.split())


def test_the_description_says_when_later_exports_matter(session) -> None:
    [tool] = [tool for tool in session[0].tools if tool.name == NAME]
    text = " ".join(tool.description.split())
    assert (
        "Both can be after `covers` for alerts, incidents, notices, fines, seedling survival and"
        " carbon: later exports change the rows of a past period."
    ) in text


def test_an_answer_has_its_values_as_of_day_gaps_and_build(session) -> None:
    result = session[1]
    assert not result.is_error, result.content
    # Values by hand from the rows in `fixtures/gold_duckdb.py`; the same as P3.
    assert result.structured_content == {
        "metric": "bioguardia_patrol_minutes",
        "grain": "hour",
        "covers": {"first": "2026-11-30", "last": "2026-12-13"},
        "as_of": "2026-12-14",
        "missing_days": [
            {"first": "2026-12-02", "last": "2026-12-02"},
            {"first": "2026-12-05", "last": "2026-12-06"},
        ],
        "newest_day": "2026-12-14",
        "stale": False,
        "build": {"id": BUILD_ID, "published_at": PUBLISHED_AT},
        "unknown_values": [],
        "notes": [
            "Days with no loaded export: 3 (`missing_days`). A day's export also brings the hours"
            " before midnight of patrols that ended on it, so values that include such a day or the"
            " day before are incomplete, and one that is null, absent or 0 there is unknown, not"
            " zero."
        ],
        "columns": ["metric_time__hour", "bioguardia_patrol_minutes"],
        "rows": [
            ["2026-12-01T08:00:00", 45.5],
            ["2026-12-01T09:00:00", 60.0],
            # Its day has no loaded export: the hour came with another day's.
            ["2026-12-02T10:00:00", 5.0],
            ["2026-12-13T05:00:00", 7.0],
        ],
    }
