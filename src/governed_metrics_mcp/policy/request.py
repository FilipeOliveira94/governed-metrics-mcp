"""A metric request as the policy sees it, whichever tool it came from.

Tools use these types for their arguments, so their input schemas carry the same names and bounds.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from governed_metrics_mcp.policy.allowlist import VALUE_PATTERN, Dimension, Grain, Metric

MAX_FILTERS = 5
MAX_VALUES = 20


class Operator(StrEnum):
    """`not_in` also keeps rows whose value is unknown, so `in` and `not_in` add up to the total."""

    IN = "in"
    NOT_IN = "not_in"


class MetricFilter(BaseModel):
    """Keeps the rows whose field is, or is not, one of the values.

    `not_in` also keeps rows whose value is unknown.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    field: Dimension
    operator: Operator
    values: Annotated[
        tuple[Annotated[str, Field(pattern=VALUE_PATTERN)], ...],
        Field(min_length=1, max_length=MAX_VALUES),
    ]


Dimensions = Annotated[tuple[Dimension, ...], Field(max_length=len(Dimension))]
Filters = Annotated[tuple[MetricFilter, ...], Field(max_length=MAX_FILTERS)]


@dataclass(frozen=True)
class MetricRequest:
    """One metric per period and dimension, from start_date to end_date, both included.

    `Grain.WHOLE_RANGE` has no periods: one value per dimension. A row counts when every filter
    keeps it.
    """

    metric: Metric
    grain: Grain
    start_date: dt.date
    end_date: dt.date
    dimensions: tuple[Dimension, ...] = ()
    filters: tuple[MetricFilter, ...] = ()

    def widened_to(self, finest: Grain) -> Grain:
        """The periods the range is widened to; `finest` is the metric's own grain.

        With no period to group by, MetricFlow widens the range to the metric's own.
        """
        return finest if self.grain is Grain.WHOLE_RANGE else self.grain
