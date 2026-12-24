"""Checks a request before any SQL is written, and builds its filters (rules 1 and 3).

It checks again what the tools' input schemas check, so a tool with a looser schema is still safe.
A refusal lists what is allowed and never repeats what was sent.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from sqlglot import exp

from governed_metrics_mcp.policy.allowlist import (
    FILTER_VALUES,
    VALUE_PATTERN,
    WHOLE_NUMBERS,
    Dimension,
)
from governed_metrics_mcp.policy.refusal import Refusal
from governed_metrics_mcp.policy.request import (
    MAX_FILTERS,
    MAX_VALUES,
    MetricFilter,
    MetricRequest,
    Operator,
)
from governed_metrics_mcp.semantic.catalog import Catalog
from governed_metrics_mcp.semantic.engine import FIRST_DATE, LAST_DATE, Dialect

# MetricFlow renders a filter as a Jinja template, also inside a quoted value.
_TEMPLATE_CHARACTERS = frozenset("{}%#")


def _one_of(names: Iterable[str]) -> str:
    return f"Use one of: {', '.join(names)}."


def _check_values(item: MetricFilter) -> None:
    if not 1 <= len(item.values) <= MAX_VALUES:
        raise Refusal("filter-value", f"A filter takes 1 to {MAX_VALUES} values.")
    listed = FILTER_VALUES[item.field]
    for value in item.values:
        if listed is not None and value not in listed:
            raise Refusal("filter-value", f"Unknown value for {item.field}. {_one_of(listed)}")
        if not isinstance(value, str) or not re.fullmatch(VALUE_PATTERN, value):
            raise Refusal(
                "filter-value",
                f"A value for {item.field} is text of 1 to 80 letters, digits, spaces"
                " and . ' ( ) _ -",
            )


def _check_zone_code(request: MetricRequest, catalog: Catalog) -> None:
    asked = {*request.dimensions, *(item.field for item in request.filters)}
    if asked.isdisjoint(catalog.unchecked_names):
        return
    raise Refusal(
        "ambiguous-zone",
        "The platform build behind this server does not check that a zone code stands for only one"
        " zone, so two zones could be merged into one value. This server therefore does not group"
        f" or filter by {Dimension.ZONE_CODE}. Leave it out, or use {Dimension.ZONE_TYPE},"
        f" {Dimension.RESERVE_NAME} or {Dimension.UF}: their values cover several zones, not one."
        " If the user needs single zones, tell them that this server needs the manifest of a"
        " newer platform build, and a restart.",
    )


def _check_dates(request: MetricRequest) -> None:
    if request.end_date < request.start_date:
        raise Refusal(
            "date-order", "end_date is before start_date: send the earlier date as start_date"
        )
    if request.start_date < FIRST_DATE or request.end_date > LAST_DATE:
        raise Refusal("date-range", f"Dates go from {FIRST_DATE} to {LAST_DATE}.")


def validate(request: MetricRequest, catalog: Catalog) -> None:
    """Raise `Refusal` unless every name, value and date in the request is allowed."""
    info = catalog.metrics.get(request.metric)
    if info is None:
        raise Refusal("metric", f"Unknown metric. {_one_of(catalog.metrics)}")
    if request.grain not in info.grains:
        raise Refusal(
            "grain", f"{info.name} is not available at this grain. {_one_of(info.grains)}"
        )
    if any(dimension not in info.dimensions for dimension in request.dimensions):
        raise Refusal(
            "dimension", f"{info.name} does not have this dimension. {_one_of(info.dimensions)}"
        )
    if len(set(request.dimensions)) < len(request.dimensions):
        raise Refusal("repeated-dimension", "Send each dimension once.")
    if len(request.filters) > MAX_FILTERS:
        raise Refusal("filter-count", f"A request takes up to {MAX_FILTERS} filters.")
    for item in request.filters:
        if item.field not in info.dimensions:
            raise Refusal(
                "filter-field",
                f"{info.name} cannot be filtered by this field. {_one_of(info.dimensions)}",
            )
        if item.operator not in tuple(Operator):
            raise Refusal("filter-operator", f"Unknown operator. {_one_of(Operator)}")
        _check_values(item)
    _check_zone_code(request, catalog)
    _check_dates(request)


def where_filter(item: MetricFilter, dialect: Dialect) -> str:
    """The MetricFlow filter for a validated item: the only place that builds one."""
    if any(_TEMPLATE_CHARACTERS.intersection(value) for value in item.values):
        raise Refusal("filter-value", "A filter value cannot contain { } % or #.")
    field = f"{{{{ Dimension('{Dimension(item.field).value}') }}}}"
    if item.field in WHOLE_NUMBERS:
        # `int` raises on anything else, so no text gets here without its quotes.
        literals = [exp.Literal.number(int(value)) for value in item.values]
    else:
        literals = [exp.Literal.string(value) for value in item.values]
    values = ", ".join(literal.sql(dialect=dialect.value) for literal in literals)
    if Operator(item.operator) is Operator.IN:
        return f"({field} IN ({values}))"
    # NOT IN alone drops the rows without a value, and the agent would not know.
    return f"({field} NOT IN ({values}) OR {field} IS NULL)"
