"""The one place that calls the model: one fixed address, one key, and a cost limit per request."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Any

import anthropic
import httpx2
from anthropic.types import Message

from harness import cost
from harness.cost import Usage
from harness.record import RunError
from harness.spending import Spending

BASE_URL = "https://api.anthropic.com"
MODEL = "claude-sonnet-5-6"
EFFORT = "medium"
MAX_OUTPUT_TOKENS = 16_000
# The region that PRICES are for. Left out, the workspace's default counts, and "us" costs 1.1 times
# as much. A workspace that does not allow this one answers 400.
# https://platform.claude.com/docs/en/manage-claude/data-residency
INFERENCE_GEO = "global"
SDK = f"anthropic {anthropic.__version__}"
# The API adds text of its own when a request has tools. Far more than it takes today.
_HIDDEN_INPUT_TOKENS = 3_000
_RETRY_WAITS = (5, 30)
_LONGEST_WAIT = 60
# There was no connection yet, so nothing can have been billed.
_NEVER_SENT = (httpx2.ConnectError, httpx2.ConnectTimeout, httpx2.PoolTimeout)


class ApiFailure(Exception):
    """The API gave no answer. The text is the error's type, status and request id, never more."""


class Api:
    def __init__(
        self,
        key: str,
        spending: Spending,
        transport: httpx2.AsyncBaseTransport | None = None,
        wait: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        # No proxy, no netrc and no redirect: the key goes to one address.
        options: dict[str, Any] = {"trust_env": False, "follow_redirects": False}
        if transport is not None:
            options["transport"] = transport
        self._client = anthropic.AsyncAnthropic(
            api_key=key,
            base_url=BASE_URL,
            # Retried here, where each attempt has a reservation of its own.
            max_retries=0,
            open_telemetry=False,
            http_client=anthropic.DefaultAsyncHttpxClient(**options),
        )
        self._spending = spending
        self._wait = wait

    async def close(self) -> None:
        await self._client.close()

    async def ask(
        self, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]
    ) -> tuple[Message, Usage]:
        """One answer of the model. Raises `ApiFailure`, or `SpendingLimit` before the request."""
        request = {
            "model": MODEL,
            "max_tokens": MAX_OUTPUT_TOKENS,
            # No `fallbacks`: another model would answer after a refusal, and this one is tested.
            "output_config": {"effort": EFFORT},
            "inference_geo": INFERENCE_GEO,
            # The prompt and tools are the same in every conversation of an arm; the second marker
            # moves along with the conversation.
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "cache_control": {"type": "ephemeral"},
            "tools": tools,
            "messages": messages,
        }
        most = _most_it_can_cost(request)
        for wait in (*_RETRY_WAITS, None):
            number = self._spending.reserve(most)
            try:
                message = await self._client.messages.create(**request)
            except anthropic.APIStatusError as exc:
                # Billing for a server error is unknown, as it is after a timeout.
                if 400 <= exc.status_code < 500:
                    self._spending.settle(number, Decimal(0))
                again = exc.status_code in (408, 409, 429) or exc.status_code >= 500
                failure, asked = _described(exc), exc.response.headers.get("retry-after", "")
            except anthropic.APIConnectionError as exc:
                if isinstance(exc.__cause__, _NEVER_SENT):
                    self._spending.settle(number, Decimal(0))
                again, failure, asked = True, _described(exc), ""
            except anthropic.APIError as exc:
                again, failure, asked = False, _described(exc), ""
            else:
                if message.model not in cost.PRICES:
                    # First, so that tokens that cannot be read do not lift the block.
                    unpriced = self._spending.mark_unpriced(number, message.model)
                    unpriced.usage = _usage(message)
                    raise RunError(f"asked for {MODEL}, and an unpriced model answered")
                usage = _usage(message)
                self._spending.settle(number, cost.cost_usd(message.model, usage))
                if message.model != MODEL:
                    raise RunError(f"asked for {MODEL}, and another model answered")
                return message, usage
            if not again or wait is None:
                break
            seconds = float(asked) if re.fullmatch(r"\d{1,4}(\.\d+)?", asked) else 0
            await self._wait(min(max(wait, seconds), _LONGEST_WAIT))
        # Outside the handler: the SDK's error holds the request and the API's own text.
        raise ApiFailure(failure)


def _described(error: anthropic.APIError) -> str:
    status = getattr(error, "status_code", None)
    request_id = getattr(error, "request_id", None) or ""
    parts = [type(error).__name__, str(status or "")]
    if re.fullmatch(r"req_\w{1,64}", request_id):
        parts.append(request_id)
    if status == 400:
        # The docs do not give the API's own words for it, which are never shown anyway.
        parts.append(f"(one cause: the workspace has to allow inference_geo {INFERENCE_GEO})")
    return " ".join(part for part in parts if part)


def _most_it_can_cost(request: dict[str, Any]) -> Decimal:
    """No token is shorter than a byte, and a cache write is the most an input token can cost."""
    price = cost.PRICES[MODEL]
    size = len(json.dumps(request, ensure_ascii=False).encode()) + _HIDDEN_INPUT_TOKENS
    dearest = max(price.input, price.cache_write, price.cache_read)
    return (size * dearest + MAX_OUTPUT_TOKENS * price.output) / 1_000_000


def _usage(message: Message) -> Usage:
    usage = message.usage
    return Usage(
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cache_read_input_tokens=usage.cache_read_input_tokens or 0,
        cache_creation_input_tokens=usage.cache_creation_input_tokens or 0,
    )
