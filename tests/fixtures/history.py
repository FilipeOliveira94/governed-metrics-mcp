"""The Gold that the Trino tests expect: the ODP-187 history, seed 7, scale 0.1.

ODP loaded it once and sealed it, so the dates are fixed. Dates read from the Gold would move with
the fault they should catch. For another history, change this file and the dates in the tests that
name it. `integration/conftest.py` fails the tests on a Gold with other export days.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Sequence

NAME = "the ODP-187 history (exports of 2026-11-01 to 2026-12-20)"

# The days of `bioguardia_ops`, the export behind every metric. ODP rejected its export of 20
# December too, so its record of loaded days ends on the 19th.
FIRST_EXPORT = dt.date(2026, 11, 1)
LAST_EXPORT = dt.date(2026, 12, 19)
FAILED_EXPORTS = (dt.date(2026, 11, 12), dt.date(2026, 11, 23), dt.date(2026, 11, 25))

# Two whole ISO weeks. More weeks are too many rows for species by zone.
WEEKS = (dt.date(2026, 11, 30), dt.date(2026, 12, 13))
# Zones were surveyed in October and November; December has only rows without a measurement.
CARBON_MONTHS = (dt.date(2026, 10, 1), dt.date(2026, 12, 31))

NO_VALUES = f"no values in the period: is this {NAME}?"


def has_values(rows: Iterable[Sequence]) -> bool:
    """Whether a row ends in a value. Null is none, nor is 0, a distinct count of no rows."""
    return any(row[-1] for row in rows)
