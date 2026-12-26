"""The Claude API as a script: the real SDK on a transport that answers from a list."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from typing import Any

import httpx2

MODEL = "claude-sonnet-5-6"
Answer = httpx2.Response | Exception | Callable[[dict[str, Any]], httpx2.Response]


def says(*blocks: dict[str, Any], stop: str = "tool_use", model: str = MODEL, **usage: int) -> Any:
    counts = {
        "input_tokens": 1_000,
        "output_tokens": 100,
        "cache_read_input_tokens": 0,
        "cache_creation_input_tokens": 0,
    } | usage
    return httpx2.Response(
        200,
        headers={"request-id": "req_ok"},
        json={
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": list(blocks),
            "stop_reason": stop,
            "stop_sequence": None,
            "usage": counts,
        },
    )


def uses(tool: str, arguments: Any, number: int = 1) -> dict[str, Any]:
    return {"type": "tool_use", "id": f"toolu_{number}", "name": tool, "input": arguments}


def thinks(signature: str) -> dict[str, Any]:
    return {"type": "thinking", "thinking": "", "signature": signature}


def text(words: str) -> dict[str, Any]:
    return {"type": "text", "text": words}


def fails(status: int, words: str = "no", **headers: str) -> httpx2.Response:
    return httpx2.Response(
        status,
        headers={"request-id": "req_failed1", **headers},
        json={"type": "error", "error": {"type": "some_error", "message": words}},
    )


class Model(httpx2.AsyncBaseTransport):
    """Gives the answers in order and keeps each request. The last answer repeats if `again`."""

    def __init__(self, answers: Iterable[Answer], again: bool = False) -> None:
        self._answers, self._again = list(answers), again
        self.requests: list[httpx2.Request] = []

    @property
    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(request.content) for request in self.requests]

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        await request.aread()
        self.requests.append(request)
        last = self._again and len(self._answers) == 1
        answer = self._answers[0] if last else self._answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        if callable(answer):
            return answer(json.loads(request.content))
        # A response object can be read once.
        return httpx2.Response(
            answer.status_code, headers=dict(answer.headers), content=answer.content
        )
