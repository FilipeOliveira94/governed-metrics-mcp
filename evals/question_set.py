"""Load and validate the evaluation question set (`questions.yaml` and `sql/`).

`validate` returns a list of problems, empty when the set is sound. It needs no platform, so CI
runs it. `check_answers.py` compares the expected answers with Trino, by hand.
"""

from __future__ import annotations

import pathlib
import re
from collections import Counter
from typing import Any

import yaml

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
BUILD_FIELDS = {"run_label", "run_prefix", "invocation_id", "semantic_manifest_sha256", "snapshots"}

# Columns that may identify an answer row: Gold dimensions, and labels a query makes up.
KEY_COLUMNS = {
    "check_day",
    "day",
    "incident_type",
    "infraction_type",
    "method",
    "scientific_name",
    "sensor",
    "severity",
    "source_id",
    "species_id",
    "taxon_group",
    "zone_id",
    "zone_type",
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


def sql_problems(sql: str) -> list[str]:
    """One read-only statement whose every relation is a BioGuardia Gold mart or dimension."""
    problems = []
    if SECRET.search(sql):
        problems.append("names a secret")
    text = re.sub(r"--[^\n]*", " ", sql)
    text = re.sub(r"'[^']*'", "''", text).strip().removesuffix(";").lower()
    if not re.match(r"(select|with)\b", text) or ";" in text:
        problems.append("is not one SELECT statement")
    # Quoted names, block comments and comma joins would hide a relation from the checks below.
    if '"' in text or "/*" in text or re.search(r"\bfrom\s+[\w.]+(\s+(as\s+)?\w+)?\s*,", text):
        problems.append("uses a quoted name, a block comment or a comma join")
    ctes = set(re.findall(r"\b(\w+)\s+as\s*\(", text))
    targets = re.findall(r"\b(?:from|join)\s+([\w.]+|\S)", text)
    dotted = re.findall(r"\b\w+\.\w+\.\w[\w.]*", text)
    for name in dict.fromkeys(targets + dotted):
        if name != "(" and name not in ctes and not RELATION.fullmatch(name):
            problems.append(f"reads {name}, not a BioGuardia Gold mart or dimension")
    if not any(RELATION.fullmatch(name) for name in targets):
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
    if not values or not rows:
        problems.append("a table needs values and rows")
    if any(len(row) != len(keys) + len(values) for row in rows):
        problems.append("a row does not match the columns")
    if len({tuple(row[: len(keys)]) for row in rows}) != len(rows):
        problems.append("two rows have the same key")
    return problems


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
        problems += [f"{question['id']}: {p}" for p in question_problems(question, sql, metrics)]

    used = Counter(t["sql"] for q in questions for t in q.get("tables", []))
    problems += [f"{name}.sql: used by no question" for name in sql.keys() - used.keys()]
    for name, text in sql.items():
        problems += [f"{name}.sql: {p}" for p in sql_problems(text)]
    return problems
