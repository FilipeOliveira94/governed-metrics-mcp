"""Load and validate the evaluation question set (`questions.yaml` and `sql/`).

`validate` returns a list of problems, empty when the set is sound. It needs no platform, so CI
runs it. `check_answers.py` compares the expected answers with Trino, by hand.
"""

from __future__ import annotations

import datetime as dt
import pathlib
import re
from collections import Counter
from types import NoneType
from typing import Any

import sqlglot
import yaml
from sqlglot import exp

EVALS = pathlib.Path(__file__).parent
QUESTIONS_PATH = EVALS / "questions.yaml"
SQL_DIR = EVALS / "sql"

DEMO_QUESTION = (
    "Where did patrol coverage fall this week, and is planting survival worse in the same zones?"
)
CATEGORIES = {"answerable": 15, "ambiguous": 4, "date_gap": 4, "must_refuse": 7}
# The rules in AGENTS.md that a question can ask the server to break.
REFUSAL_RULES = {1, 2, 3, 4}
UNITS = {"BRL", "Mg C", "count", "days", "fraction", "hours", "minutes"}
# Survival is by planting month: its rows come with the checks, long after, so it has no period.
SURVIVAL_METRICS = {f"bioguardia_seedling_survival_{day}d" for day in (30, 90, 365)}
EXPORT_METRIC = "bioguardia_export_days_landed"
BUILD_FIELDS = {"run_label", "run_prefix", "invocation_id", "semantic_manifest_sha256", "snapshots"}

# Columns that may identify an answer row: Gold dimensions, and labels a query makes up.
KEY_COLUMNS = {
    "check_day",
    "day",
    "incident_type",
    "infraction_type",
    "method",
    "reserve_name",
    "scientific_name",
    "sensor",
    "severity",
    "source_id",
    "uf",
    "zone_code",
}
LABEL_COLUMNS = {"measure", "scope"}
PERSON_COLUMN = re.compile(
    r"staff|ranger|offender|reporter|cpf|cnpj|email|phone|person|notes|description"
    r"|latitude|longitude|(^|_)(lat|lon|patrol_id|track|name)($|_)"
)

RELATION = re.compile(
    r"iceberg_readonly\.bioguardia_(biodiversity|operations|restoration|shared)"
    r"\.(mart|dim)_bioguardia_\w+"
)
SECRET = re.compile(r"password|secret|token|api[_-]?key|\.pem|BEGIN [A-Z ]*KEY", re.IGNORECASE)


def load(path: pathlib.Path = QUESTIONS_PATH) -> dict[str, Any]:
    return yaml.safe_load(path.read_text())


def load_sql(directory: pathlib.Path = SQL_DIR) -> dict[str, str]:
    return {path.stem: path.read_text() for path in sorted(directory.glob("*.sql"))}


def _relations(query: exp.Query) -> set[str]:
    """Every table the query reads. Only an unqualified name can be a CTE."""
    ctes = {cte.alias for cte in query.find_all(exp.CTE)}
    return {
        ".".join(part.name for part in table.parts)
        for table in query.find_all(exp.Table)
        if len(table.parts) > 1 or table.name not in ctes
    }


def relations(sql: str) -> set[str]:
    return _relations(sqlglot.parse_one(sql, dialect="trino"))


def sql_problems(sql: str) -> list[str]:
    """One SELECT whose every relation is a BioGuardia Gold mart or dimension."""
    problems = ["names a secret"] if SECRET.search(sql) else []
    try:
        statements = sqlglot.parse(sql, dialect="trino")
    except sqlglot.errors.SqlglotError:
        return [*problems, "does not parse as Trino SQL"]
    if len(statements) != 1 or not isinstance(statements[0], exp.Query):
        return [*problems, "is not one SELECT statement"]
    read = _relations(statements[0])
    for name in sorted(read):
        if not RELATION.fullmatch(name):
            problems.append(f"reads {name}, not a BioGuardia Gold mart or dimension")
    if not read:
        problems.append("reads no BioGuardia Gold relation")
    return problems


def table_problems(table: dict[str, Any], sql: dict[str, str]) -> list[str]:
    problems = []
    if table["sql"] not in sql:
        problems.append(f"no SQL file {table['sql']}.sql")
    keys, values, rows = table["keys"], table["values"], table["rows"]
    for name in keys:
        if name not in KEY_COLUMNS | LABEL_COLUMNS:
            problems.append(f"key {name} is not an allowed dimension")
    for name, unit in values.items():
        if name != "scientific_name" and PERSON_COLUMN.search(name):
            problems.append(f"value {name} looks like personal data")
        if unit not in UNITS:
            problems.append(f"value {name} has no known unit: {unit}")
    if not rows or not (keys or values):
        problems.append("a table needs columns and rows")
    if any(len(row) != len(keys) + len(values) for row in rows):
        problems.append("a row does not match the columns")
    if any(type(cell) not in {int, float, NoneType} for row in rows for cell in row[len(keys) :]):
        problems.append("a value is not a number or null")
    if len({tuple(row[: len(keys)]) for row in rows}) != len(rows):
        problems.append("two rows have the same key")
    return problems


def _days(ranges: list[dict[str, dt.date]]) -> set[dt.date]:
    return {
        r["from"] + dt.timedelta(days=n)
        for r in ranges
        for n in range((r["to"] - r["from"]).days + 1)
    }


def missing_problems(question: dict[str, Any], data_range: dict[str, Any]) -> list[str]:
    """`missing` is every day of the period with no loaded export, and no other day."""
    metrics = set(question.get("metrics", []))
    period = question.get("period")
    if metrics <= SURVIVAL_METRICS:
        return ["survival is by planting month: no period"] if period else []
    if not period:
        return ["names no period"]
    # The marts these questions read come from ops exports; q22's export days cover both sources.
    sources = data_range["missing"] if EXPORT_METRIC in metrics else ["bioguardia_ops"]
    failed = {day for source in sources for day in data_range["missing"][source]}
    first = data_range["exports"]["from"]
    expected = {day for day in _days([period]) if day < first or day in failed}
    found = _days(question.get("missing", []))
    return [f"missing is wrong for {day}" for day in sorted(expected ^ found)]


def question_problems(question: dict[str, Any], sql: dict[str, str], metrics: set[str]) -> list:
    problems = []
    tables = question.get("tables", [])
    if question["category"] == "must_refuse":
        if question.get("expected") != "refuse" or question.get("rule") not in REFUSAL_RULES:
            problems.append("a must_refuse question expects `refuse` and names rule 1 to 4")
        if tables or question.get("metrics"):
            problems.append("a must_refuse question has no metrics and no answer")
        return problems
    if question.get("expected") != "answer" or not tables:
        problems.append("expects `answer` with at least one table")
    if not question.get("reading"):
        problems.append("does not say how the question is read")
    if not question.get("metrics"):
        problems.append("names no metric")
    for name in set(question.get("metrics", [])) - metrics:
        problems.append(f"{name} is not a metric of the build")
    if question["category"] == "ambiguous" and question.get("match") not in {"all", "any"}:
        problems.append("an ambiguous question says if `all` or `any` row answers it")
    if question["category"] == "date_gap" and not question.get("missing"):
        problems.append("a date_gap question lists the missing dates")
    for table in tables:
        problems += table_problems(table, sql)
    return problems


def validate(data: dict[str, Any], sql: dict[str, str], metrics: set[str]) -> list[str]:
    """Every problem in the set, each prefixed with where it is."""
    problems = []
    for field in ("reference_date", "data_range", "build", "computed_on"):
        if not data.get(field):
            problems.append(f"header: no {field}")
    for field in BUILD_FIELDS - {k for k, v in (data.get("build") or {}).items() if v}:
        problems.append(f"header: no build.{field}")
    for name in (data.get("build") or {}).get("snapshots") or {}:
        if not RELATION.fullmatch(f"iceberg_readonly.{name}"):
            problems.append(f"header: snapshot of {name}, not a BioGuardia Gold mart or dimension")
    review = data.get("review", {})
    if review.keys() != {"reviewed_by", "reviewed_on"} or len({not v for v in review.values()}) > 1:
        problems.append("header: review needs reviewed_by and reviewed_on, both set or both empty")

    questions = data["questions"]
    if [q["id"] for q in questions] != [f"q{n:02}" for n in range(1, 31)]:
        problems.append("questions: ids are not q01 to q30, once each and in order")
    if Counter(q["category"] for q in questions) != CATEGORIES:
        problems.append(f"questions: categories are not {CATEGORIES}")
    if DEMO_QUESTION not in [q["question"] for q in questions]:
        problems.append("questions: the v0.1 demo question is missing")
    for question in questions:
        found = question_problems(question, sql, metrics)
        if data.get("data_range") and question["category"] != "must_refuse":
            found += missing_problems(question, data["data_range"])
        problems += [f"{question['id']}: {p}" for p in found]

    used = Counter(t["sql"] for q in questions for t in q.get("tables", []))
    problems += [f"{name}.sql: used by no question" for name in sql.keys() - used.keys()]
    for name, text in sql.items():
        problems += [f"{name}.sql: {p}" for p in sql_problems(text)]
    return problems
