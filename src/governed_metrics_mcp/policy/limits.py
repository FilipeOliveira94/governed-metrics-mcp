"""How much one request may ask for, and what the agent reads when it asks for more (rule 4).

The limits are code, not settings: an MCP client launches the server and could change a setting.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from governed_metrics_mcp.policy.allowlist import Grain
from governed_metrics_mcp.policy.refusal import Refusal
from governed_metrics_mcp.policy.request import MAX_FILTERS, MetricRequest
from governed_metrics_mcp.semantic.catalog import MetricInfo

_FIVE_YEARS = 1830
_MAX_DAYS = {
    Grain.HOUR: 31,
    Grain.DAY: 366,
    Grain.WEEK: _FIVE_YEARS,
    Grain.MONTH: _FIVE_YEARS,
    Grain.QUARTER: _FIVE_YEARS,
    Grain.YEAR: _FIVE_YEARS,
    Grain.WHOLE_RANGE: _FIVE_YEARS,
}


@dataclass(frozen=True)
class Limits:
    max_days: Mapping[Grain, int] = field(default_factory=lambda: dict(_MAX_DAYS))
    max_rows: int = 5_000
    timeout_seconds: float = 30
    max_scan_bytes: int = 1_000_000_000


LIMITS = Limits()


class Limit(StrEnum):
    """The refusal's `rule` for each limit."""

    TIME_RANGE = "time-range-limit"
    ROWS = "row-limit"
    TIMEOUT = "timeout"
    SCAN = "scan-limit"


class LimitHit(Exception):
    """A running query passed one of `limits` and was stopped."""

    def __init__(self, limit: Limit, limits: Limits) -> None:
        super().__init__(limit.value)
        self.limit = limit
        self.limits = limits


def check_range(request: MetricRequest, info: MetricInfo, limits: Limits) -> None:
    """Raise `Refusal` when the range is longer than its grain allows."""
    days = (request.end_date - request.start_date).days + 1
    allowed = limits.max_days[request.grain]
    if days <= allowed:
        return
    message = (
        f"The range is {days:,} days; the limit at {request.grain} grain is {allowed:,} days."
        f" Ask for {allowed:,} days or fewer per request"
    )
    longer = [g for g in _coarser(request, info) if limits.max_days[g] >= days]
    if longer:
        message += f", or use a coarser grain: {', '.join(longer)}"
    raise Refusal(Limit.TIME_RANGE, f"{message}.")


def limit_refusal(
    limit: Limit, request: MetricRequest, info: MetricInfo, limits: Limits
) -> Refusal:
    """The refusal for a query that passed a limit, with the ways to narrow this request."""
    reached = _reached(limit, limits)
    ways = []
    grain = request.widened_to(info.grains[0])
    periods = _period(request.start_date, grain) != _period(request.end_date, grain)
    # Without a period, each row is a group: a shorter range has about as many.
    if periods and not (limit is Limit.ROWS and request.grain is Grain.WHOLE_RANGE):
        ways.append("ask for a shorter range")
        # A coarser grain returns fewer rows but reads as much data.
        if limit is Limit.ROWS and (coarser := _coarser(request, info)):
            ways.append(f"use a coarser grain ({', '.join(coarser)})")
    filtered = {item.field for item in request.filters}
    unfiltered = [d for d in request.dimensions if d not in filtered]
    # A filter reads its column too, so dropping only filtered dimensions reads as much data.
    if unfiltered if limit is Limit.SCAN else request.dimensions:
        ways.append("ask for fewer dimensions")
    if limit is Limit.ROWS and unfiltered and len(request.filters) < MAX_FILTERS:
        ways.append(f"filter by {' or '.join(unfiltered)}")
    if not ways:
        return Refusal(limit, f"{reached} This request cannot be made narrower: {_again(limit)}.")
    return Refusal(limit, f"{reached} To narrow the request: {'; or '.join(ways)}.")


def check_refusal(limit: Limit, limits: Limits, check: str) -> Refusal:
    """The refusal when one of the server's own checks behind an answer passed a limit."""
    return Refusal(
        limit,
        f"{_reached(limit, limits)} It was the server's own check of {check}, not your request,"
        f" so a narrower request does not help: {_again(limit)}.",
    )


def _reached(limit: Limit, limits: Limits) -> str:
    return {
        Limit.ROWS: f"The answer has more than {limits.max_rows:,} rows, the row limit.",
        Limit.TIMEOUT: f"The query was stopped at the time limit of {limits.timeout_seconds:g} s.",
        Limit.SCAN: f"The query read more than the scan limit of {_size(limits.max_scan_bytes)}.",
    }[limit]


def _again(limit: Limit) -> str:
    # Time also passes while a busy warehouse queues the query; rows and bytes do not change.
    again = "send it once more later" if limit is Limit.TIMEOUT else "do not send it again"
    return f"{again}, and tell the user which limit it reached"


def _coarser(request: MetricRequest, info: MetricInfo) -> list[Grain]:
    order = list(Grain)
    return [g for g in info.grains if order.index(g) > order.index(request.grain)]


def _period(day: dt.date, grain: Grain) -> tuple[int, ...]:
    """The period a day is in. Dates cannot split a day, so an hour range narrows by day."""
    match grain:
        case Grain.WEEK:
            return day.isocalendar()[:2]
        case Grain.MONTH:
            return (day.year, day.month)
        case Grain.QUARTER:
            return (day.year, (day.month - 1) // 3)
        case Grain.YEAR:
            return (day.year,)
        case _:
            return (day.toordinal(),)


def _size(count: int) -> str:
    for unit, size in (("GB", 10**9), ("MB", 10**6), ("kB", 10**3)):
        if count >= size:
            return f"{count / size:g} {unit}"
    return f"{count} bytes"
