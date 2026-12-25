"""Compare the expected answers in `questions.yaml` with their SQL on Trino. By hand, never in CI.

    uv run python evals/check_answers.py print    # each SQL file's result, as YAML rows
    uv run python evals/check_answers.py check    # exit 1 when an answer or the data differs
    uv run python evals/check_answers.py review   # the review sheet, in Markdown (no Trino)

Reads as the read-only `governed-metrics-mcp` user. The password and CA certificate come from
`~/.config/odp/trino/governed-metrics-mcp/` (`GMM_TRINO_SECRETS_DIR` overrides it) at run time.
"""

from __future__ import annotations

import datetime as dt
import math
import os
import pathlib
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from typing import Any

import question_set as qs
import trino

USER = "governed-metrics-mcp"
SECRETS_DIR = pathlib.Path(
    os.environ.get("GMM_TRINO_SECRETS_DIR", "~/.config/odp/trino/governed-metrics-mcp")
).expanduser()
BATCHES = (("1", 0, 10), ("2", 10, 19), ("3", 19, 30))


def run(sql: str) -> tuple[list[str], list[list[Any]]]:
    """Columns and rows of one statement, on its own connection."""
    connection = trino.dbapi.connect(
        host=os.environ.get("GMM_TRINO_HOST", "localhost"),
        port=int(os.environ.get("GMM_TRINO_PORT", "8443")),
        user=USER,
        http_scheme="https",
        auth=trino.auth.BasicAuthentication(USER, (SECRETS_DIR / "password").read_text().strip()),
        verify=str(SECRETS_DIR / "trino-cert.pem"),
        catalog="iceberg_readonly",
        request_timeout=60,
    )
    try:
        cursor = connection.cursor()
        cursor.execute(sql.strip().removesuffix(";"))
        rows = [list(row) for row in cursor.fetchall()]
        return [column[0] for column in cursor.description], rows
    finally:
        connection.close()


def run_all(sql: dict[str, str]) -> dict[str, tuple[list[str], list[list[Any]]]]:
    with ThreadPoolExecutor(4) as pool:
        return dict(zip(sql, pool.map(run, sql.values()), strict=True))


def same(expected: Any, actual: Any) -> bool:
    """Counts, dates, text and decimal sums exactly; floating-point values to 1e-9, relative."""
    if expected is None or actual is None:
        return expected is actual
    if isinstance(actual, Decimal):
        return Decimal(str(expected)) == actual
    if isinstance(actual, float):
        return isinstance(expected, int | float) and math.isclose(expected, actual, rel_tol=1e-9)
    return type(expected) is type(actual) and expected == actual


def table_differences(table: dict[str, Any], columns: list[str], rows: list[list]) -> list[str]:
    expected_columns = [*table["keys"], *table["values"]]
    if columns != expected_columns:
        return [f"columns are {columns}, expected {expected_columns}"]
    if len(rows) != len(table["rows"]):
        return [f"{len(rows)} rows, expected {len(table['rows'])}"]
    return [
        f"row {number}: {actual}, expected {expected}"
        for number, (expected, actual) in enumerate(zip(table["rows"], rows, strict=True), 1)
        if len(expected) != len(actual) or not all(map(same, expected, actual))
    ]


def snapshot_sql(relation: str) -> str:
    schema, table = relation.split(".")
    return (
        "select cast(snapshot_id as varchar) from "  # noqa: S608 - names from the committed file
        f'iceberg_readonly.{schema}."{table}$snapshots" order by committed_at desc limit 1'
    )


def check(data: dict[str, Any], sql: dict[str, str]) -> list[str]:
    snapshots = data["build"]["snapshots"]
    unknown = [r for r in snapshots if not qs.RELATION.fullmatch(f"iceberg_readonly.{r}")]
    if unknown:
        return [f"{name}: not a BioGuardia Gold mart or dimension" for name in unknown]
    read = set().union(*map(qs.relations, sql.values()))
    problems = [
        f"{name}: read by the SQL, but its snapshot is not recorded"
        for name in sorted(read - {f"iceberg_readonly.{relation}" for relation in snapshots})
    ]
    current = run_all({relation: snapshot_sql(relation) for relation in snapshots})
    problems += [
        f"{relation}: snapshot {current[relation][1][0][0]}, expected {snapshot}"
        for relation, snapshot in snapshots.items()
        if current[relation][1] != [[str(snapshot)]]
    ]
    results = run_all(sql)
    for question in data["questions"]:
        for table in question.get("tables", []):
            found = table_differences(table, *results[table["sql"]])
            problems += [f"{question['id']} {table['sql']}: {problem}" for problem in found]
    return problems


def yaml_value(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, float):
        return repr(float(f"{value:.10g}"))
    return str(value)


def cell(value: Any, unit: str | None) -> str:
    if value is None:
        return "no data"
    if unit == "fraction":
        return f"{value:.2%}"
    if unit is not None:
        return f"{value:,}" if isinstance(value, int) else f"{value:,.2f}"
    return str(value)


def ranges(missing: list[dict[str, dt.date]]) -> str:
    return ", ".join(
        f"{m['from']}" if m["from"] == m["to"] else f"{m['from']} to {m['to']}" for m in missing
    )


def review(data: dict[str, Any], sql: dict[str, str]) -> str:
    """One section per batch: question, outcome, reading, answer, and the SQL folded below."""
    today = data["reference_date"]
    monday, day = today - dt.timedelta(days=today.weekday()), dt.timedelta(days=1)
    out = [
        f'"Today" is {today}. This week is {monday} to {monday + 6 * day}, last week is '
        f"{monday - 7 * day} to {monday - day}. "
        "Reply OK per batch, or name the question and the fix."
    ]
    for name, start, stop in BATCHES:
        batch = data["questions"][start:stop]
        out.append(f"## Batch {name}: {batch[0]['id']} to {batch[-1]['id']}")
        for q in batch:
            out.append(f"### {q['id']} · {q['category']}\n\n**{q['question']}**")
            if q["expected"] == "refuse":
                out.append(f"Refuse, rule {q['rule']}. {q['reading']}")
                continue
            out.append(q["reading"])
            for table in q["tables"]:
                units = [None] * len(table["keys"]) + list(table["values"].values())
                columns = [*table["keys"], *(f"{n} ({u})" for n, u in table["values"].items())]
                lines = [columns, ["---"] * len(columns)]
                lines += [[cell(*c) for c in zip(r, units, strict=True)] for r in table["rows"]]
                out.append("\n".join(f"| {' | '.join(line)} |" for line in lines))
            if q.get("match"):
                out.append(f"Accepted: {q['match']} of the rows above.")
            if q.get("missing"):
                out.append(f"Must report as missing: {ranges(q['missing'])}.")
            text = "\n\n".join(sql[table["sql"]].strip() for table in q["tables"])
            out.append(f"<details><summary>SQL</summary>\n\n```sql\n{text}\n```\n\n</details>")
    return "\n\n".join(out)


def main(mode: str) -> int:
    sql, data = qs.load_sql(), qs.load()
    if bad := [f"{name}.sql: {p}" for name, text in sql.items() for p in qs.sql_problems(text)]:
        print("\n".join(bad))
        return 1
    if mode == "print":
        for name, (columns, rows) in run_all(sql).items():
            print(f"{name}: {', '.join(columns)}")
            for row in rows:
                print(f"  - [{', '.join(map(yaml_value, row))}]")
        return 0
    if mode == "review":
        print(review(data, sql))
        return 0
    problems = check(data, sql)
    print("\n".join(problems) or f"{len(sql)} SQL results equal the expected answers")
    return 1 if problems else 0


if __name__ == "__main__":
    if len(sys.argv) != 2 or not re.fullmatch("print|check|review", sys.argv[1]):
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
