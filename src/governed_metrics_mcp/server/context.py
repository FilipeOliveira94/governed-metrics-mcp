"""What every tool gets when it is registered."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from governed_metrics_mcp.semantic.catalog import Catalog
from governed_metrics_mcp.semantic.engine import Dialect

RunSql = Callable[[str], Sequence[tuple]]


@dataclass(frozen=True)
class ServerContext:
    """`run_sql` is None in the real server until the policy and its limits exist (v0.1)."""

    catalog: Catalog
    dialect: Dialect
    run_sql: RunSql | None = None
