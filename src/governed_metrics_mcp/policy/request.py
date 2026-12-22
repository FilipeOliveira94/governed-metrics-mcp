"""A metric request as the policy sees it, whichever tool it came from."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from governed_metrics_mcp.policy.allowlist import Dimension, Grain, Metric


@dataclass(frozen=True)
class MetricRequest:
    """One metric per period and dimension, from start_date to end_date, both included."""

    metric: Metric
    grain: Grain
    start_date: dt.date
    end_date: dt.date
    dimensions: tuple[Dimension, ...] = ()
