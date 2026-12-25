"""One module per tool, each with `register(server, context)`. `TOOLS` is what the server offers."""

from __future__ import annotations

from governed_metrics_mcp.server.tools import explain_metric, list_metrics, query_metric

TOOLS = (list_metrics.register, query_metric.register, explain_metric.register)
