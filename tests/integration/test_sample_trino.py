"""GMM-14: the committed sample holds the rows of the Gold it was exported from.

It needs that Gold: the ODP-187 history, at the build `sample/sample.json` names. Only reads, as
the `governed-metrics-mcp` user. Never runs in CI.

Run: `uv run pytest -m integration -s tests/integration/test_sample_trino.py`
"""

from __future__ import annotations

import datetime as dt
import os
import pathlib
import sys

import pytest
from fixtures.query import answers
from fixtures.reference import answer_rows, reference_rows, reference_sql, same

from governed_metrics_mcp.__main__ import DEFAULT_TRINO_DIR
from governed_metrics_mcp.policy.allowlist import Dimension, Grain, Metric
from governed_metrics_mcp.policy.limits import LIMITS
from governed_metrics_mcp.sample import METRICS, SAMPLE_DIR, TABLES, load_tables, read_info
from governed_metrics_mcp.sample import sample_context as load_context
from governed_metrics_mcp.semantic.manifest import READ_CATALOG
from governed_metrics_mcp.server.warehouse import connect_readonly, trino_runner

sys.path.insert(0, str(pathlib.Path(__file__).parents[2] / "scripts"))

import export_sample  # noqa: E402

pytestmark = pytest.mark.integration

SECRETS_DIR = pathlib.Path(os.environ.get("GMM_TRINO_SECRETS_DIR", DEFAULT_TRINO_DIR)).expanduser()
INFO = read_info(SAMPLE_DIR)


@pytest.fixture(scope="module")
def query():
    if not (SECRETS_DIR / "password").is_file():
        pytest.skip(f"no Trino credentials in {SECRETS_DIR}")
    return trino_runner(lambda: connect_readonly(SECRETS_DIR))


@pytest.mark.parametrize("name", list(TABLES))
def test_a_table_has_the_rows_of_gold(query, name) -> None:
    table = TABLES[name]
    with load_tables(SAMPLE_DIR, INFO) as conn:
        sample = conn.execute(
            f"SELECT {', '.join(table.columns)} FROM {READ_CATALOG}.{table.schema}.{name}"  # noqa: S608
        ).fetchall()
    gold = query(export_sample.table_sql(name, INFO.days))
    assert len(sample) == len(gold) > 0
    assert set(sample) == set(gold)
    print(f"{name}: {len(gold)} rows equal")


@pytest.mark.parametrize("metric", METRICS)
def test_a_metric_on_the_sample_equals_hand_written_sql_on_trino(query, metric) -> None:
    survival = metric not in (Metric.PATROL_MINUTES, Metric.PATROLLED_ZONE_HOURS)
    first = INFO.days.first
    if survival:
        days = LIMITS.max_days[Grain.WHOLE_RANGE]
        first = INFO.days.last - dt.timedelta(days=days - 1)
    cases = [(Grain.WHOLE_RANGE, by) for by in ((), (Dimension.ZONE_CODE,), (Dimension.UF,))]
    cases.append((Grain.MONTH if survival else Grain.DAY, ()))
    requests = [
        {"metric": metric, "grain": grain, "dimensions": list(by)}
        | {"start_date": str(first), "end_date": str(INFO.days.last)}
        for grain, by in cases
    ]
    for (grain, by), found in zip(cases, answers(load_context(), requests), strict=True):
        days = [dt.date.fromisoformat(found["covers"][end]) for end in ("first", "last")]
        expected = reference_rows(metric, grain, query(reference_sql(metric, grain, by, *days)))
        assert any(value for _, value in expected)
        assert same(metric, answer_rows(found, by), expected), (grain, by)
