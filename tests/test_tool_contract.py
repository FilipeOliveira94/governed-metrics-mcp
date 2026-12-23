"""GMM-8: no tool takes free text, and none ignores an argument it does not know (rule 1)."""

from __future__ import annotations

import asyncio
import datetime as dt
import importlib
import pkgutil
from typing import Annotated

import pytest
from fixtures import request_tool
from fixtures.published import write_published
from fixtures.scratch_log import scratch_log
from pydantic import BaseModel, Field

from governed_metrics_mcp.semantic.catalog import load_catalog
from governed_metrics_mcp.semantic.engine import Dialect
from governed_metrics_mcp.server import tools
from governed_metrics_mcp.server.app import create_server
from governed_metrics_mcp.server.context import ServerContext
from governed_metrics_mcp.server.registration import add_tool

# Every module in `server/tools`, so a new tool is covered before it is in `TOOLS`.
REGISTER = {
    name: importlib.import_module(f"{tools.__name__}.{name}").register
    for _, name, _ in pkgutil.iter_modules(tools.__path__)
}


def problems(schema: dict) -> list[str]:
    """The parts of an input schema that accept free text, any value or unknown keys."""
    found = []

    def visit(node, path: str) -> None:
        if not isinstance(node, dict):
            found.append(f"{path}: accepts any value")
            return
        if "$ref" in node:
            return  # `$defs` are visited below
        options = [o for key in ("anyOf", "oneOf", "allOf") for o in node.get(key, [])]
        for index, option in enumerate(options):
            visit(option, f"{path}|{index}")
        kind = node.get("type")
        if options:
            return
        if kind == "string":
            if not any(node.get(key) for key in ("enum", "format", "pattern")):
                found.append(f"{path}: free text")
        elif kind == "array":
            visit(node.get("items"), f"{path}[]")
        elif kind == "object":
            if node.get("additionalProperties") is not False:
                found.append(f"{path}: unknown keys")
            for name, child in node.get("properties", {}).items():
                visit(child, f"{path}.{name}")
        elif kind not in {"integer", "number", "boolean", "null"}:
            found.append(f"{path}: accepts any value")

    visit(schema, "$")
    for name, definition in schema.get("$defs", {}).items():
        visit(definition, name)
    return found


def schemas(context, *register) -> dict[str, dict]:
    listed = asyncio.run(create_server(context, register, scratch_log()).list_tools())
    return {tool.name: tool.input_schema for tool in listed}


@pytest.fixture(scope="module")
def context(tmp_path_factory):
    catalog = load_catalog(write_published(tmp_path_factory.mktemp("published")))
    return ServerContext(catalog, Dialect.DUCKDB, lambda sql: [])


def test_no_tool_takes_free_text_or_unknown_arguments(context) -> None:
    assert set(tools.TOOLS) <= set(REGISTER.values())
    found = schemas(context, *REGISTER.values(), request_tool.register)
    assert {"list_metrics", "query_metric", request_tool.NAME} <= set(found)
    assert {name: problems(schema) for name, schema in found.items() if problems(schema)} == {}


class Loose(BaseModel):
    day: dt.date


def text(value: str) -> None: ...
def optional_text(value: str | None = None) -> None: ...
def texts(value: list[str]) -> None: ...
def untyped(value) -> None: ...
def mapping(value: dict[str, int]) -> None: ...
def loose_model(value: Loose) -> None: ...
def patterned(value: Annotated[str, Field(pattern="^a$")], count: int, day: dt.date) -> None: ...


@pytest.mark.parametrize(
    ("function", "expected"),
    [
        (text, ["$.value: free text"]),
        (optional_text, ["$.value|0: free text"]),
        (texts, ["$.value[]: free text"]),
        (untyped, ["$.value: free text"]),
        (mapping, ["$.value: unknown keys"]),
        (loose_model, ["Loose: unknown keys"]),
        (patterned, []),
    ],
    ids=lambda value: getattr(value, "__name__", ""),
)
def test_the_contract_check_finds_planted_problems(context, function, expected) -> None:
    [schema] = schemas(context, lambda server, _: add_tool(server, function)).values()
    assert problems(schema) == expected


def test_a_tool_without_arguments_refuses_one(context) -> None:
    server = create_server(context, tools.TOOLS, scratch_log())
    with pytest.raises(Exception, match="Extra inputs are not permitted"):
        asyncio.run(server.call_tool("list_metrics", {"sql": "SELECT 1"}))
