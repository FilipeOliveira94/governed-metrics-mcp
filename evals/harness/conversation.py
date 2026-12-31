"""One question to the model in one arm, from an empty conversation to its answer."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from harness.answer import Submission
from harness.api import Api, ApiFailure
from harness.arms import Arm, PlatformFailure
from harness.prompt import submit_tool
from harness.record import SUBMIT_TOOL, Call, Ended, Request, Text, Transcript
from harness.record import Arm as ArmName
from harness.spending import SpendingLimit

MAX_REQUESTS = 20


def tools_of(arm: Arm) -> list[dict[str, Any]]:
    return [*arm.tools, submit_tool()]


async def converse(
    api: Api,
    arm: Arm,
    name: ArmName,
    system: str,
    question_id: str,
    question: str,
    on_interrupt: Callable[[Transcript], None] | None = None,
) -> Transcript:
    """The recorded conversation. It ends as `error`, with the reason, on a failure that is not
    the model's, or when the next request could pass the spending limit. `on_interrupt` gets what
    there is when anything else ends it, Ctrl+C included, before that error goes on."""
    requests: list[Request] = []
    steps: list[Text | Call] = []

    def result(ended: Ended, error: str | None = None) -> Transcript:
        return Transcript(
            question=question_id, arm=name, ended=ended, error=error, requests=requests, steps=steps
        )

    try:
        ended = await _exchange(api, arm, system, question, requests, steps)
    except ApiFailure as exc:
        return result(Ended.ERROR, f"API: {exc}")
    except PlatformFailure as exc:
        return result(Ended.ERROR, f"platform: {exc}")
    except SpendingLimit:
        return result(Ended.ERROR, "the spending limit")
    except (asyncio.CancelledError, KeyboardInterrupt, Exception):
        if on_interrupt is not None:
            on_interrupt(result(Ended.ERROR, "conversation interrupted"))
        raise
    return result(ended)


async def _exchange(
    api: Api,
    arm: Arm,
    system: str,
    question: str,
    requests: list[Request],
    steps: list[Text | Call],
) -> Ended:
    tools = tools_of(arm)
    messages: list[dict[str, Any]] = [{"role": "user", "content": question}]
    for _ in range(MAX_REQUESTS):
        message, usage = await api.ask(system, tools, messages)
        requests.append(Request(model=message.model, stop_reason=message.stop_reason, usage=usage))
        # Never the thinking blocks. They go back to the API as they came, below.
        steps += [Text(text=b.text) for b in message.content if b.type == "text"]
        match message.stop_reason:
            case "tool_use":
                pass
            case "end_turn":
                return Ended.NO_ANSWER
            case "max_tokens" | "model_context_window_exceeded":
                return Ended.LIMIT
            case "refusal":
                return Ended.SAFETY
            case _:
                raise ApiFailure("a stop reason that the harness does not know")
        results = []
        for block in message.content:
            if block.type != "tool_use":
                continue
            call = await _call(arm, block.name, block.input)
            steps.append(call)
            if call.tool == SUBMIT_TOOL and not call.is_error:
                return Ended.SUBMITTED
            results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": call.result,
                    "is_error": call.is_error,
                }
            )
        messages += [
            {"role": "assistant", "content": [b.to_dict(mode="json") for b in message.content]},
            {"role": "user", "content": results},
        ]
    return Ended.LIMIT


async def _call(arm: Arm, tool: str, arguments: Any) -> Call:
    if tool != SUBMIT_TOOL:
        result = await arm.call(tool, arguments)
        return Call(
            tool=tool,
            input=arguments,
            result=result.text,
            is_error=result.is_error,
            rule=result.rule,
        )
    try:
        # As JSON, where a date is text: the same reading that a stored transcript gets.
        Submission.model_validate_json(json.dumps(arguments))
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(map(str, e['loc'])) or 'form'}: {e['msg']}"
            for e in exc.errors(include_input=False, include_url=False)[:10]
        )
        return Call(tool=tool, input=arguments, result=f"Not accepted. {problems}", is_error=True)
    return Call(tool=tool, input=arguments, result="Accepted.")
