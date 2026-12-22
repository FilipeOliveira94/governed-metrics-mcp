"""The one exception a tool raises to turn a request down."""

from __future__ import annotations

from mcp.server.mcpserver.exceptions import ToolError


class Refusal(ToolError):
    """The agent reads `message`; `rule` is a fixed name, safe for the audit log.

    The SDK passes a `ToolError`'s text to the client and hides that of any other exception.
    """

    def __init__(self, rule: str, message: str) -> None:
        super().__init__(message)
        self.rule = rule
