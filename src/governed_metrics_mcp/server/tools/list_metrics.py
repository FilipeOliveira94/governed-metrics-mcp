"""`list_metrics`: the governed metrics an agent can ask for."""

from __future__ import annotations

from dataclasses import dataclass

from mcp.server.mcpserver import MCPServer

from governed_metrics_mcp.semantic.catalog import MetricInfo
from governed_metrics_mcp.semantic.published import Build
from governed_metrics_mcp.server.context import ServerContext
from governed_metrics_mcp.server.registration import add_tool


@dataclass(frozen=True)
class MetricList:
    build: Build
    metrics: list[MetricInfo]


def register(server: MCPServer, context: ServerContext) -> None:
    answer = MetricList(context.catalog.build, list(context.catalog.metrics.values()))

    def list_metrics() -> MetricList:
        """The governed metrics, with the dimensions and time grains each one can be grouped by.

        Read a metric's `grain_note` before grouping it: it says how its values add up. `build` is
        the data platform build the definitions come from and when it was published.
        """
        return answer

    add_tool(server, list_metrics)
