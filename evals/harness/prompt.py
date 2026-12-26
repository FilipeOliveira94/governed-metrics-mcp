"""What both arms are told. The text and the answer form are the same; the data tools differ."""

from __future__ import annotations

import datetime as dt
from typing import Any

from harness.answer import Submission
from harness.record import SUBMIT_TOOL

_SYSTEM = f"""\
You answer questions about BioGuardia, an agency that looks after nature reserves. Find the answer
with the data tools, then give it with `{SUBMIT_TOOL}`. Only that form is read: nobody sees any
other text, and nobody can answer a question of yours.

Today is {{today}}.

How to fill in the form:
- `outcome` is `answer` when you have an answer. It is `no_data` when the data covers this but has
  nothing for that period. It is `refuse` when the tools cannot or may not answer the question.
- Submit only what the question asks for. Give one answer: no alternatives and no extra totals.
- A table has one row per item and one column for each name and each number. Use one table for
  each thing asked.
- Write a number alone in its cell, not rounded, in the unit of the data: no unit, no percent sign
  and no words. The unit goes in the column's `unit`. A share runs from 0 to 1.
- Write names and codes as the tools return them, each in a column of its own.
- A change is the later value minus the earlier one. Give both values too.
- No data is null, not 0. Keep a column that was asked for even when it has only nulls.
- In `missing_days`, name the days in the question's period that have no loaded export.
- When a "where" question gives no number of places, give the 10 largest.
- Remarks go in `note`.
"""


def system_prompt(today: dt.date) -> str:
    return _SYSTEM.format(today=today.isoformat())


def _bare(schema: Any) -> Any:
    """Without the titles and docstrings of the Python classes, which are not for the model."""
    if isinstance(schema, list):
        return [_bare(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    return {
        name: {key: _bare(item) for key, item in value.items()}
        if name in ("properties", "$defs")
        else _bare(value)
        for name, value in schema.items()
        if name not in ("title", "description")
    }


def submit_tool() -> dict[str, Any]:
    return {
        "name": SUBMIT_TOOL,
        "description": "Give the answer to the question. An accepted form ends the conversation.",
        "input_schema": _bare(Submission.model_json_schema()),
    }
