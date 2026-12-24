"""`query_metric`: a metric's values, with how recent and complete the data behind them is."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Any

from mcp.server.mcpserver import MCPServer

from governed_metrics_mcp.policy.allowlist import (
    ARRIVAL,
    WHOLE_NUMBERS,
    Arrival,
    Grain,
    Metric,
)
from governed_metrics_mcp.policy.freshness import DayRange, Freshness, check_freshness
from governed_metrics_mcp.policy.request import Dimensions, Filters, MetricRequest
from governed_metrics_mcp.semantic.published import Build
from governed_metrics_mcp.server.context import ServerContext
from governed_metrics_mcp.server.registration import add_tool
from governed_metrics_mcp.server.warehouse import UnknownValues, run_request


@dataclass(frozen=True)
class MetricAnswer:
    metric: Metric
    grain: Grain
    covers: DayRange
    as_of: dt.date | None
    missing_days: list[DayRange]
    newest_day: dt.date | None
    stale: bool
    build: Build
    unknown_values: list[UnknownValues]
    notes: list[str]
    columns: list[str]
    # Lists, not objects: about half the size at the row limit.
    rows: list[list[str | float | None]]


def _cell(value: Any, column: str, grain: Grain) -> str | float | None:
    if column in WHOLE_NUMBERS and value is not None:
        return str(value)
    if isinstance(value, dt.date):
        # DuckDB returns every period as a datetime. Only an hour has a time worth showing.
        hourly = grain is Grain.HOUR or not isinstance(value, dt.datetime)
        return (value if hourly else value.date()).isoformat()
    return value if value is None or isinstance(value, str) else float(value)


def _notes(
    metric: Metric, fresh: Freshness, unknown: list[UnknownValues], today: dt.date
) -> list[str]:
    """What is wrong with the data behind the answer, in words."""
    notes = []
    if fresh.as_of is None:
        notes.append(
            "No day in `covers` has a loaded export. Any value shown is incomplete, and one that is"
            " null, absent or 0 is unknown, not zero."
        )
    elif fresh.missing_days:
        missing = sum((r.last - r.first).days + 1 for r in fresh.missing_days)
        covered = (fresh.covers.last - fresh.covers.first).days + 1
        if ARRIVAL[metric] is Arrival.WITH_ITS_DAY:
            notes.append(
                f"{missing} of the {covered} days in `covers` have no loaded export"
                " (`missing_days`). Values that include them are incomplete, and one that is"
                " null, absent or 0 there is unknown, not zero."
            )
        elif ARRIVAL[metric] is Arrival.NEXT_DAY:
            notes.append(
                f"Days with no loaded export: {missing} (`missing_days`). A day's export also"
                " brings the hours before midnight of patrols that ended on it, so values that"
                " include such a day or the day before are incomplete, and one that is null,"
                " absent or 0 there is unknown, not zero."
            )
        else:
            notes.append(
                "The rows of this metric also change with exports after their period, and"
                f" {missing} days that can matter have no loaded export (`missing_days`). Any value"
                " can be incomplete, and one that is null, absent or 0 is unknown, not zero."
            )
    if fresh.newest_day is None:
        notes.append("The platform has no loaded day at all.")
    elif fresh.stale:
        age = (today - fresh.newest_day).days
        notes.append(
            f"The data is old: the platform's newest loaded day is {fresh.newest_day}, {age} days"
            " ago."
        )
    if unknown:
        notes.append(
            "Some filter values do not exist in the data (`unknown_values`), so they matched"
            " nothing. Check their spelling."
        )
    return notes


def register(server: MCPServer, context: ServerContext) -> None:
    def query_metric(
        metric: Metric,
        grain: Grain,
        start_date: dt.date,
        end_date: dt.date,
        dimensions: Dimensions = (),
        filters: Filters = (),
    ) -> MetricAnswer:
        """Values of a governed metric per period and dimension, both dates included.

        For one value over all the days asked for, or one per dimension, use the grain
        `whole_range`. Never add up or average the values of several periods yourself: that is
        wrong for ratios, averages, distinct counts and stocks.

        Report `as_of` with any number, and everything in `notes`: they say when data is missing or
        old. `covers` are the days the values include: whole periods, so they can differ from the
        days asked for at both ends. At `whole_range` they are whole periods of the metric's finest
        grain. `as_of` is the latest loaded day the values include, and `missing_days` are the days
        with no loaded export that can leave them incomplete; such a day can still hold a few hours
        of data. Both can be after `covers` for alerts, incidents, notices, fines, seedling
        survival and carbon: later exports change the rows of a past period. For patrols they reach
        one day past `covers`: a patrol that ends after midnight comes with the next day's export.
        `newest_day` is the latest loaded day of all the data; `stale` is true when it is more than
        two days ago.

        `columns` names the values in each of `rows`. Times are local, with no UTC offset. A period
        or group with no data has no row; a null dimension is a value the data does not know. At
        `whole_range` with no dimensions there is always one row: its value is null, or 0 for
        species richness, when there is no data.

        A row counts when every filter keeps it. `not_in` also counts rows whose value is unknown,
        so `in` and `not_in` together count every row. Their values add up to the total for counts
        and sums only, not for ratios, averages or distinct counts. `unknown_values` are filter
        values that do not exist in the data. A value that exists and has no row had nothing
        recorded on the loaded days. A null average or ratio only had nothing to compute it from:
        alerts can be recorded and still wait for their validation.
        """
        request = MetricRequest(metric, grain, start_date, end_date, dimensions, filters)
        result = run_request(context, request)
        today = context.today()
        finest = context.catalog.metrics[metric].grains[0]
        fresh = check_freshness(request, finest, result.loaded_days, today)
        return MetricAnswer(
            metric=metric,
            grain=grain,
            covers=fresh.covers,
            as_of=fresh.as_of,
            missing_days=fresh.missing_days,
            newest_day=fresh.newest_day,
            stale=fresh.stale,
            build=context.catalog.build,
            unknown_values=result.unknown_values,
            notes=_notes(metric, fresh, result.unknown_values, today),
            columns=list(result.columns),
            rows=[
                [
                    _cell(value, column, grain)
                    for column, value in zip(result.columns, row, strict=True)
                ]
                for row in result.rows
            ],
        )

    add_tool(server, query_metric)
