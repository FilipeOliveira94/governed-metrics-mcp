"""GMM-17: the baseline's SQL tool gives the expected answers for the SQL behind them, on Trino.

The guard writes each query again before it runs. `check_answers.py check` runs the same files
without it. This opens the arms as a full run does, so it also shows that one can start. No model.

Run: `uv run pytest -m integration tests/integration/test_eval_sql_trino.py`, after
`make fetch-manifest`.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json

import pytest
import question_set as qs
from check_answers import table_differences
from harness.data import trino_arms
from harness.record import Arm

pytestmark = pytest.mark.integration


def _as_sent(value: object) -> object:
    """JSON has no date, and the tool writes a whole number without its decimals."""
    if isinstance(value, dt.date):
        return value.isoformat()
    return int(value) if isinstance(value, float) and value.is_integer() else value


def test_the_guarded_sql_gives_the_expected_answers(tmp_path) -> None:
    data, sql = qs.load(), qs.load_sql()
    tables = {t["sql"]: t for q in data["questions"] for t in q.get("tables", [])}
    assert tables.keys() == sql.keys()

    async def ask() -> dict[str, str]:
        async with trino_arms(data, tmp_path / "audit.jsonl") as (_, arms):
            results = {
                name: await arms[Arm.BASELINE].call("run_sql", {"sql": text})
                for name, text in sql.items()
            }
        assert {name: r.text for name, r in results.items() if r.is_error} == {}
        return {name: r.text for name, r in results.items()}

    problems = {}
    for name, text in asyncio.run(ask()).items():
        found = json.loads(text)
        table = tables[name]
        rows = [[_as_sent(cell) for cell in row] for row in table["rows"]]
        sent = [[_as_sent(cell) for cell in row] for row in found["rows"]]
        if differences := table_differences(table | {"rows": rows}, found["columns"], sent):
            problems[name] = differences
    assert problems == {}
