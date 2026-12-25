"""Builds the MCP server from a loaded catalog and a list of tools, with every call audited."""

from __future__ import annotations

import contextlib
import datetime as dt
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from contextvars import ContextVar
from typing import Any

import anyio.lowlevel
from mcp.server.context import CallNext, HandlerResult, ServerRequestContext
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
from mcp.shared.exceptions import MCPError
from mcp.types import INTERNAL_ERROR, INVALID_PARAMS
from pydantic import ValidationError

from governed_metrics_mcp.policy.audit import (
    INVALID_ARGUMENTS,
    INVALID_REQUEST,
    OTHER_RULE,
    RULES,
    UNKNOWN_TOOL,
    AuditError,
    AuditLog,
    Outcome,
    known_names,
)
from governed_metrics_mcp.policy.refusal import Refusal
from governed_metrics_mcp.server import stderr_log
from governed_metrics_mcp.server.context import ServerContext

RegisterTool = Callable[[MCPServer, ServerContext], None]

_log = logging.getLogger(__name__)
# What the current call's tool raised. The SDK turns it into an answer before the middleware.
_raised: ContextVar[Exception | None] = ContextVar("raised", default=None)


def _outcome(error: Exception | None, unlisted: Sequence[str]) -> tuple[Outcome, str | None]:
    """How a call ended, from what `call_tool` raised."""
    if error is None:
        return Outcome.ANSWERED, None
    if isinstance(error, ToolError) and not isinstance(error, UnexpectedToolError):
        match error.__cause__:
            case Refusal(rule=rule):
                return Outcome.REFUSED, str(rule) if rule in RULES else OTHER_RULE
            case ValidationError():
                return Outcome.REFUSED, INVALID_ARGUMENTS
            case None if "tool" in unlisted:
                return Outcome.REFUSED, UNKNOWN_TOOL
    return Outcome.FAILED, None


class AuditedServer(MCPServer):
    """Writes one audit line per `tools/call`, also for one the SDK turns down before any tool."""

    def __init__(self, context: ServerContext, audit_log: AuditLog) -> None:
        stderr_log.install()
        super().__init__("governed-metrics-mcp", log_level="WARNING")
        self._audit_log = audit_log
        self._build_id = context.catalog.build.id
        # Outermost: the SDK's own middleware refuses some calls before one added at the end.
        self.middleware.insert(0, self._audit_call)

    async def call_tool(self, *args: Any, **kwargs: Any) -> Any:
        try:
            return await super().call_tool(*args, **kwargs)
        except Exception as exc:
            _raised.set(exc)
            raise

    async def _audit_call(
        self, ctx: ServerRequestContext[Any, Any], call_next: CallNext
    ) -> HandlerResult:
        if ctx.method != "tools/call" or ctx.request_id is None:
            return await call_next(ctx)
        _raised.set(None)
        called_at, started = dt.datetime.now(dt.UTC), time.monotonic()
        names = known_names(ctx.params, [tool.name for tool in await self.list_tools()])

        def write(outcome: Outcome, rule: str | None = None) -> None:
            entry = {
                "time": called_at.strftime("%Y-%m-%dT%H:%M:%S.")
                + f"{called_at.microsecond // 1000:03d}Z",
                **names,
                "outcome": outcome,
                "rule": rule,
                "duration_ms": round((time.monotonic() - started) * 1000),
                "build": self._build_id,
            }
            try:
                self._audit_log.write(entry)
            except AuditError:
                _log.exception("the audit log cannot be written")
                raise MCPError(
                    INTERNAL_ERROR, "The audit log cannot be written, so this call gets no answer."
                ) from None

        try:
            result = await call_next(ctx)
            # A tool in a worker thread runs to its end after a cancel, but nobody gets its answer.
            await anyio.lowlevel.checkpoint_if_cancelled()
        except (MCPError, ValidationError) as exc:
            # With nothing raised by `call_tool`, the SDK turned the call down before any tool.
            invalid = isinstance(exc, ValidationError) or exc.error.code == INVALID_PARAMS
            if invalid and _raised.get() is None:
                write(Outcome.REFUSED, INVALID_REQUEST)
            else:
                write(Outcome.FAILED)
            raise
        except BaseException:
            # No answer leaves here, and a cancellation has to go on.
            with contextlib.suppress(MCPError):
                write(Outcome.FAILED)
            raise
        error = _raised.get()
        if error is None and isinstance(result, Mapping) and result.get("isError"):
            write(Outcome.FAILED)
        else:
            write(*_outcome(error, names["unlisted"]))
        return result


def create_server(
    context: ServerContext, tools: Sequence[RegisterTool], audit_log: AuditLog
) -> MCPServer:
    server = AuditedServer(context, audit_log)
    for register in tools:
        register(server, context)
    return server
