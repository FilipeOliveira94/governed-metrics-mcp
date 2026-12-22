"""Builds the MCP server from a loaded catalog and a list of tools."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from mcp.server.mcpserver import MCPServer

from governed_metrics_mcp.server.context import ServerContext

RegisterTool = Callable[[MCPServer, ServerContext], None]


def create_server(context: ServerContext, tools: Sequence[RegisterTool]) -> MCPServer:
    # At the SDK's default level (INFO), MetricFlow logs every step of every query to stderr.
    server = MCPServer("governed-metrics-mcp", log_level="WARNING")
    for register in tools:
        register(server, context)
    return server
