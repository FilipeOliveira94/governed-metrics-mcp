"""The one way a tool function becomes an MCP tool."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from mcp.server.mcpserver import MCPServer


def add_tool(server: MCPServer, function: Callable[..., Any]) -> None:
    """Register `function` under its own name, with its docstring as the description.

    The SDK drops arguments a tool does not declare, so a `filter` sent to a tool without one would
    return the unfiltered number. Here an unknown argument is refused, and the schema says so.
    """
    server.add_tool(function)
    # The SDK has no public way to reach the tool or to set this; tests/test_tool_contract.py
    # fails if an update changes either.
    tool = server._tool_manager.get_tool(function.__name__)
    if tool is None:
        raise RuntimeError(f"the SDK did not register {function.__name__}")
    arguments = tool.fn_metadata.arg_model
    arguments.model_config = {**arguments.model_config, "extra": "forbid"}
    arguments.model_rebuild(force=True)
    tool.parameters = arguments.model_json_schema(by_alias=True)
