"""GMM-14: `make demo` answers the v0.1 question from the sample, or fails loudly."""

from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
import json
import pathlib
import subprocess
import sys
from types import SimpleNamespace

import pytest
from fixtures.scratch_log import scratch_log
from mcp import Client

from governed_metrics_mcp.sample import SAMPLE_DIR, load_tables, read_info, sample_context
from governed_metrics_mcp.server.app import create_server
from governed_metrics_mcp.server.tools import TOOLS

ROOT = pathlib.Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import demo  # noqa: E402

INFO = read_info(SAMPLE_DIR)
MONDAY = dt.date(2026, 12, 7)
# Written apart from the demo and from MetricFlow. Zones are grouped by id.
BY_HAND = f"""
    WITH patrols AS (
        SELECT zone_id,
               SUM(CASE WHEN hour_start < TIMESTAMP '{INFO.this_week.first}' THEN patrol_minutes
                        ELSE 0 END) AS before,
               SUM(CASE WHEN hour_start < TIMESTAMP '{INFO.this_week.first}' THEN 0
                        ELSE patrol_minutes END) AS after
        FROM iceberg_readonly.bioguardia_operations.mart_bioguardia_patrol_coverage
        WHERE hour_start < TIMESTAMP '{INFO.this_week.last + dt.timedelta(days=1)}'
        GROUP BY zone_id
    ), survival AS (
        SELECT zone_id, SUM(surviving_seedlings) AS alive, SUM(seedlings_checked) AS checked
        FROM iceberg_readonly.bioguardia_restoration.mart_bioguardia_planting_survival
        WHERE check_day = 90 AND seedlings_checked > 0
        GROUP BY zone_id
    )
    SELECT zone_code, before, after, alive, checked
    FROM patrols
    JOIN iceberg_readonly.bioguardia_shared.dim_bioguardia_zones USING (zone_id)
    LEFT JOIN survival USING (zone_id)
    ORDER BY after - before, zone_code"""  # noqa: S608
ALL_ZONES = """
    SELECT CAST(SUM(surviving_seedlings) AS DOUBLE) / SUM(seedlings_checked)
    FROM iceberg_readonly.bioguardia_restoration.mart_bioguardia_planting_survival
    WHERE check_day = 90 AND seedlings_checked > 0"""


@pytest.fixture(scope="module")
def found():
    async def session():
        async with Client(create_server(sample_context(), TOOLS, scratch_log())) as client:
            return await demo.investigate(client, INFO)

    return asyncio.run(session())


def test_its_figures_equal_hand_written_sql(found) -> None:
    with load_tables(SAMPLE_DIR, INFO) as conn:
        rows = conn.execute(BY_HAND).fetchall()
        [(everywhere,)] = conn.execute(ALL_ZONES).fetchall()
    fell = [row for row in rows if row[2] < row[1]]
    assert (found.zones, len(found.fell)) == (len(rows), len(fell))

    planted = [row for row in fell if row[4]]
    for shown, expected in ((found.largest, fell), (found.largest_with_survival, planted)):
        assert len(shown) == 10
        for fall, (zone, before, after, *_) in zip(shown, expected, strict=False):
            assert fall.zone == zone
            assert (fall.last_week, fall.this_week) == pytest.approx((before, after))
    for zone, _, _, alive, checked in planted[:10]:
        assert found.survival[zone] == pytest.approx(float(alive) / checked)
    together = float(sum(row[3] for row in planted[:10])) / sum(row[4] for row in planted[:10])
    assert found.together == pytest.approx(together)
    assert found.everywhere == pytest.approx(everywhere)


def test_the_command_answers_with_no_settings_and_logs_each_call(tmp_path) -> None:
    result = subprocess.run(  # noqa: S603
        [sys.executable, str(ROOT / "scripts" / "demo.py")],
        env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "TMPDIR": str(tmp_path)},
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    for text in (
        demo.QUESTION,
        "All data is synthetic",
        f"This week is {INFO.this_week.first} to {INFO.this_week.last}",
        "of these 10 zones have no survival data",
        "Together: ",
        "All zones: ",
        "Days with no loaded export: ",
        "Note: The data is old",
        INFO.build,
    ):
        assert text in result.stdout
    [log] = tmp_path.glob("governed-metrics-demo-*/audit.jsonl")
    lines = [json.loads(line) for line in log.read_text().splitlines()]
    assert [(line["tool"], line["outcome"], line["metric"]) for line in lines] == [
        ("query_metric", "answered", demo.PATROLS),
        *[("query_metric", "answered", demo.SURVIVAL)] * 3,
    ]


def test_a_zone_without_a_patrol_in_a_week_counts_as_zero() -> None:
    rows = [
        ["2026-11-30", "A", 60.0],
        ["2026-11-30", "B", 90.0],
        ["2026-12-07", "B", 30.0],
        ["2026-11-30", "D", 60.0],
        ["2026-12-07", "C", 10.0],
        ["2026-11-30", None, 500.0],
    ]
    zones, fell = demo.falls(rows, MONDAY)
    assert zones == 4
    # Equal falls are in the order of the zone code. Zone C rose, and null is no zone.
    assert [(fall.zone, fall.change) for fall in fell] == [("A", -60), ("B", -60), ("D", -60)]


@pytest.mark.parametrize(
    ("together", "says"),
    [(0.70, "10.0 points lower"), (0.85, "5.0 points higher"), (0.80001, "the same")],
)
def test_the_words_follow_the_figures(found, together, says) -> None:
    text = demo.report(dataclasses.replace(found, together=together, everywhere=0.8), INFO)
    assert f"Survival in these 10 zones is {says}." in text


def test_a_zone_in_both_lists_is_said_to_be(found) -> None:
    survival = {found.largest[0].zone: 0.5} | found.survival
    text = demo.report(dataclasses.replace(found, survival=survival), INFO)
    assert "9 of these 10 zones have no survival data" in text
    assert "1 of these zones is also in the first list" in text


def test_a_note_on_any_of_the_answers_is_printed(found) -> None:
    assert len(found.answers) == 4
    for i, answer in enumerate(found.answers):
        noted = [*found.answers]
        noted[i] = {**answer, "notes": [*answer["notes"], "only here"]}
        text = demo.report(dataclasses.replace(found, answers=noted), INFO)
        assert text.count("  Note: only here") == 1


class Scripted:
    """A client whose answers are given; `None` is a refusal."""

    def __init__(self, *tables: list[list] | None) -> None:
        self.tables = list(tables)

    async def call_tool(self, name: str, arguments: dict) -> SimpleNamespace:
        rows = self.tables.pop(0)
        if rows is None:
            text = [SimpleNamespace(text="refused: narrower")]
            return SimpleNamespace(is_error=True, content=text, structured_content=None)
        columns = [*(["metric_time__week"] if arguments["grain"] == "week" else [])]
        columns += [*arguments.get("dimensions", []), arguments["metric"]]
        answer = {"metric": arguments["metric"], "columns": columns, "rows": rows}
        return SimpleNamespace(is_error=False, content=[], structured_content=answer)


WEEKS = [["2026-11-30", "A", 60.0], ["2026-12-07", "A", 0.0]]


def test_the_scripted_client_can_answer() -> None:
    """The control: the failures below come from what each one changes."""
    client = Scripted(WEEKS, [["A", 0.8]], [[0.8]], [[0.9]])
    assert asyncio.run(demo.investigate(client, INFO)).together == 0.8


@pytest.mark.parametrize(
    ("tables", "says"),
    [
        ([None], "refused: narrower"),
        ([[]], "is empty"),
        ([WEEKS, None], "refused: narrower"),
        ([WEEKS, [["A", None]]], "no zone where coverage fell has a survival figure"),
        ([WEEKS, [["B", 0.8]]], "no zone where coverage fell has a survival figure"),
        ([WEEKS, [["A", 0.8]], [[None]], [[0.9]]], "no survival figure for the zones"),
        ([WEEKS, [["A", 0.8]], [[0.8]], [[None]]], "no survival figure for all zones"),
    ],
)
def test_a_missing_part_of_the_answer_is_an_error(tables, says, monkeypatch, capsys) -> None:
    async def run(info, audit_log):
        return await demo.investigate(Scripted(*tables), info)

    monkeypatch.setattr(demo, "_run", run)
    assert demo.main() == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert says in captured.err


def test_a_server_that_does_not_start_is_an_error(monkeypatch, capsys) -> None:
    monkeypatch.setattr(sys, "executable", "/bin/false")
    assert demo.main() == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("demo: MCPError: ") and captured.err.count("\n") == 1


def test_a_sample_that_is_not_there_is_an_error(monkeypatch, capsys, tmp_path) -> None:
    monkeypatch.setattr(demo, "SAMPLE_DIR", tmp_path)
    assert demo.main() == 1
    assert "cannot read" in capsys.readouterr().err
