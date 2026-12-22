"""The one way a tool function becomes an MCP tool."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from mcp.server.mcpserver import MCPServer


def add_tool(server: MCPServer, function: Callable[..., Any]) -> None:
    """Register `function` under its own name, with its docstring as the description."""
    server.add_tool(function)
