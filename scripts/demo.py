"""Answer the v0.1 demo question from the committed sample: `make demo`.

A scripted MCP client, with no LLM. It starts the sample server over stdio and calls `query_metric`
as an agent would. It needs no platform, credentials or settings, and it exits with an error when
any part of the answer is missing.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import pathlib
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from mcp import Client, MCPError, StdioServerParameters, stdio_client

from governed_metrics_mcp.__main__ import AUDIT_LOG_VARIABLE
from governed_metrics_mcp.policy.freshness import DayRange
from governed_metrics_mcp.sample import SAMPLE_DIR, SampleError, SampleInfo, read_info

QUESTION = (
    "Where did patrol coverage fall this week, and is planting survival worse in the same zones?"
)
PATROLS, SURVIVAL = "bioguardia_patrol_minutes", "bioguardia_seedling_survival_90d"
ZONE = "zone__zone_code"
TOP = 10
# Every planting month: as many days as one request may cover.
PLANTING_DAYS = 1830
TIMEOUT_S = 120


class DemoError(Exception):
    """A part of the answer is missing."""


@dataclass(frozen=True)
class Fall:
    zone: str
    last_week: float
    this_week: float

    @property
    def change(self) -> float:
        return self.this_week - self.last_week


@dataclass(frozen=True)
class Findings:
    """The answer. `survival` has the zones with seedlings checked at 90 days, and no other."""

    zones: int
    fell: Sequence[Fall]
    survival: Mapping[str, float]
    together: float
    everywhere: float
    answers: Sequence[Mapping]

    @property
    def largest(self) -> Sequence[Fall]:
        return self.fell[:TOP]

    @property
    def largest_with_survival(self) -> Sequence[Fall]:
        return with_survival(self.fell, self.survival)


def with_survival(fell: Sequence[Fall], survival: Mapping[str, float]) -> Sequence[Fall]:
    return [fall for fall in fell if fall.zone in survival][:TOP]


def falls(rows: Sequence[Sequence], this_monday: dt.date) -> tuple[int, list[Fall]]:
    """How many zones had a patrol, and those with fewer minutes this week, largest fall first.

    `rows` are week, zone code and minutes. A zone with no row in a week had no patrol in it.
    """
    weeks: dict[str, list[float]] = {}
    for week, zone, minutes in rows:
        if zone is not None:
            weeks.setdefault(zone, [0.0, 0.0])[week == str(this_monday)] += minutes
    fell = [Fall(zone, *minutes) for zone, minutes in weeks.items() if minutes[1] < minutes[0]]
    return len(weeks), sorted(fell, key=lambda fall: (fall.change, fall.zone))


async def ask(client: Client, metric: str, **arguments) -> Mapping:
    result = await client.call_tool("query_metric", {"metric": metric, **arguments})
    if result.is_error or not result.structured_content:
        text = " ".join(getattr(part, "text", "") for part in result.content)
        raise DemoError(f"no answer about {metric}: {text}")
    if not result.structured_content["rows"]:
        raise DemoError(f"the answer about {metric} is empty")
    return result.structured_content


def _table(answer: Mapping, *columns: str) -> list[list]:
    order = [answer["columns"].index(column) for column in columns]
    return [[row[i] for i in order] for row in answer["rows"]]


def _value(answer: Mapping, where: str) -> float:
    [[value]] = _table(answer, answer["metric"])
    if value is None:
        raise DemoError(f"there is no survival figure for {where}")
    return value


async def investigate(client: Client, info: SampleInfo) -> Findings:
    patrols = await ask(
        client,
        PATROLS,
        grain="week",
        start_date=str(info.last_week.first),
        end_date=str(info.this_week.last),
        dimensions=[ZONE],
    )
    zones, fell = falls(_table(patrols, "metric_time__week", ZONE, PATROLS), info.this_week.first)

    planted = {
        "grain": "whole_range",
        "start_date": str(info.days.last - dt.timedelta(days=PLANTING_DAYS - 1)),
        "end_date": str(info.days.last),
    }
    by_zone = await ask(client, SURVIVAL, **planted, dimensions=[ZONE])
    survival = {
        zone: value
        for zone, value in _table(by_zone, ZONE, SURVIVAL)
        if zone is not None and value is not None
    }
    compared = [fall.zone for fall in with_survival(fell, survival)]
    if not compared:
        raise DemoError("no zone where coverage fell has a survival figure")
    # A ratio over several zones is not the average of their ratios, so the server works it out.
    these = [{"field": ZONE, "operator": "in", "values": compared}]
    together = await ask(client, SURVIVAL, **planted, filters=these)
    everywhere = await ask(client, SURVIVAL, **planted)
    return Findings(
        zones,
        fell,
        survival,
        _value(together, "the zones where coverage fell"),
        _value(everywhere, "all zones"),
        (patrols, by_zone, together, everywhere),
    )


def _week(days: DayRange) -> str:
    return f"{days.first} to {days.last}"


def _fall_lines(rows: Sequence[Fall], survival: Mapping[str, float]) -> list[str]:
    lines = ["  Zone      Last week  This week  Change   90-day survival"]
    for fall in rows:
        alive = f"{survival[fall.zone]:.1%}" if fall.zone in survival else "no data"
        lines.append(
            f"  {fall.zone:<9} {fall.last_week:>9,.0f} {fall.this_week:>10,.0f}"
            f" {fall.change:>7,.0f}   {alive}"
        )
    return lines


def _data_lines(answer: Mapping) -> tuple[str, ...]:
    missing = [
        first if first == last else f"{first} to {last}"
        for first, last in ((days["first"], days["last"]) for days in answer["missing_days"])
    ]
    return (
        f"- {answer['metric']}: covers {answer['covers']['first']} to {answer['covers']['last']},"
        f" as of {answer['as_of']}",
        f"  Days with no loaded export: {', '.join(missing) or 'none'}",
        *(f"  Note: {note}" for note in answer["notes"]),
    )


def report(found: Findings, info: SampleInfo) -> str:
    largest, compared = found.largest, found.largest_with_survival
    both = sum(fall in largest for fall in compared)
    without = sum(fall.zone not in found.survival for fall in largest)
    # In tenths of a point, as printed, so that the words never contradict the figures.
    points = round(found.together * 100, 1) - round(found.everywhere * 100, 1)
    verdict = f"{abs(points):.1f} points {'lower' if points < 0 else 'higher'}"
    if not round(points, 1):
        verdict = "the same"
    return "\n".join(
        [
            QUESTION,
            "",
            "All data is synthetic: BioGuardia is a fictitious agency.",
            f"This week is {_week(info.this_week)}, the latest week in the sample with every day"
            f" loaded. Last week is {_week(info.last_week)}.",
            "",
            "1. Where did coverage fall?",
            f"Patrol minutes fell in {len(found.fell)} of the {found.zones} zones patrolled in"
            f" either week. The {len(largest)} largest falls:",
            "",
            *_fall_lines(largest, found.survival),
            "",
            f"{without} of these {len(largest)} zones have no survival data: the sample has no"
            " seedlings there with a 90-day check.",
            "",
            "2. Is survival worse where coverage fell?",
            f"Only {len(found.survival)} zones have 90-day survival data. These are the"
            f" {len(compared)} largest falls among them; {both or 'none'} of these zones"
            f" {'is' if both == 1 else 'are'} also in the first list:",
            "",
            *_fall_lines(compared, found.survival),
            "",
            f"Together: {found.together:.1%}. All zones: {found.everywhere:.1%}. Survival in these"
            f" {len(compared)} zones is {verdict}. One week and {len(compared)} zones do not show"
            " that one causes the other.",
            "",
            "Data behind the answer",
            # The survival answers cover the same days: the same lines are printed once.
            *(line for lines in dict.fromkeys(map(_data_lines, found.answers)) for line in lines),
            f"- Platform build: {found.answers[0]['build']['id']}",
        ]
    )


async def _run(info: SampleInfo, audit_log: pathlib.Path) -> Findings:
    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "governed_metrics_mcp.sample"],
        env={AUDIT_LOG_VARIABLE: str(audit_log)},
    )
    async with asyncio.timeout(TIMEOUT_S), Client(stdio_client(server)) as client:
        return await investigate(client, info)


def main() -> int:
    try:
        info = read_info(SAMPLE_DIR)
        audit_log = pathlib.Path(tempfile.mkdtemp(prefix="governed-metrics-demo-")) / "audit.jsonl"
        found = asyncio.run(_run(info, audit_log))
    except Exception as exc:
        # The MCP client puts what stopped a session inside exception groups.
        cause = exc
        while isinstance(cause, ExceptionGroup):
            cause = cause.exceptions[0]
        if not isinstance(cause, (DemoError, SampleError, MCPError, TimeoutError, OSError)):
            raise
        print(f"demo: {type(cause).__name__}: {cause}", file=sys.stderr)
        return 1
    print(report(found, info))
    print(f"- Audit log of these calls: {audit_log}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
