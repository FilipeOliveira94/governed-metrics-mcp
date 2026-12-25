"""What every tool gets when it is registered."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from governed_metrics_mcp.semantic.catalog import Catalog
from governed_metrics_mcp.semantic.engine import Dialect

RunSql = Callable[[str], Sequence[tuple]]
# The agency's export days are local days, at -03:00 all year.
_AGENCY_TIME = dt.timezone(dt.timedelta(hours=-3))


def _today() -> dt.date:
    return dt.datetime.now(_AGENCY_TIME).date()


@dataclass(frozen=True)
class ServerContext:
    """`run_sql` comes from `server/warehouse.py`, and only `run_request` there may call it.

    It is None only in tests of tools that run nothing. The age of the data counts up to `today`.
    """

    catalog: Catalog
    dialect: Dialect
    run_sql: RunSql | None = None
    today: Callable[[], dt.date] = _today
