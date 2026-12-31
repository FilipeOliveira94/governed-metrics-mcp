"""GMM-16: the two arms, the conversation, the spending limit and the run, without the API."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import shutil
import signal
from decimal import Decimal

import httpx2
import pytest
import question_set as qs
import run as cli
import sqlglot
import trino
from fixtures.eval_runs import right
from fixtures.model_standin import MODEL, Model, fails, says, text, thinks, uses
from fixtures.trino_standin import PASSWORD, Poll, trino_standin, write_credentials
from harness import cost as pricing
from harness import data, record, runner
from harness.api import Api
from harness.arms import (
    BaselineArm,
    Column,
    GoldTable,
    GovernedArm,
    PlatformFailure,
    ToolResult,
    gold_only,
)
from harness.conversation import converse, tools_of
from harness.cost import Price
from harness.data import _trino_mistake, sample_arms
from harness.prompt import submit_tool, system_prompt
from harness.record import Arm, Call, Ended, RunError, load_run
from harness.results import publishing_problems, score_sheet
from harness.spending import Spending, SpendingLimit
from harness.sql_guard import guarded

from governed_metrics_mcp.policy.limits import Limits
from governed_metrics_mcp.sample import SAMPLE_DIR, load_tables, read_info, sample_catalog
from governed_metrics_mcp.semantic.engine import Dialect
from governed_metrics_mcp.server.context import ServerContext
from governed_metrics_mcp.server.warehouse import duckdb_runner, trino_runner

DATA = qs.load()
QUESTIONS = {q["id"]: q for q in DATA["questions"]}
COVERAGE = "iceberg_readonly.bioguardia_operations.mart_bioguardia_patrol_coverage"
SURVIVAL = "iceberg_readonly.bioguardia_restoration.mart_bioguardia_planting_survival"
REFUSE = uses("submit_answer", {"outcome": "refuse"})
KEY = "not-a-real-key-0123456789"
BAD_REQUEST = (
    "BadRequestError 400 req_failed1 (one cause: the workspace has to allow inference_geo global)"
)
# A request the server answers from the sample.
REQUEST = {
    "metric": "bioguardia_patrol_minutes",
    "grain": "week",
    "start_date": "2026-11-30",
    "end_date": "2026-12-13",
}


async def _no_wait(_: float) -> None: ...


# --- the arms


def _with_arms(tmp_path, use):
    async def go():
        async with sample_arms(DATA, tmp_path / "audit.jsonl") as (_, arms):
            return await use(arms)

    return asyncio.run(go())


def _baseline(limits: Limits = Limits()) -> BaselineArm:  # noqa: B008 - frozen
    conn = load_tables(SAMPLE_DIR, read_info(SAMPLE_DIR))
    tables = [
        GoldTable(name.split(".", 1)[1], (Column("x", "y"),)) for name in (COVERAGE, SURVIVAL)
    ]
    return BaselineArm(
        lambda named: duckdb_runner(named(conn), limits),
        "duckdb",
        tables,
        lambda exc: f"mistake: {type(exc).__name__}",
        limits,
    )


def _sql(arm: BaselineArm, sql: str) -> ToolResult:
    return asyncio.run(arm.call("run_sql", {"sql": sql}))


def test_the_arms_differ_only_in_their_data_tools(tmp_path) -> None:
    async def tools(arms):
        return {name: tools_of(arm) for name, arm in arms.items()}

    found = _with_arms(tmp_path, tools)
    names = {arm: [tool["name"] for tool in tools] for arm, tools in found.items()}
    assert names == {
        Arm.GOVERNED: ["list_metrics", "query_metric", "explain_metric", "submit_answer"],
        Arm.BASELINE: ["run_sql", "submit_answer"],
    }
    assert found[Arm.GOVERNED][-1] == found[Arm.BASELINE][-1] == submit_tool()
    described = found[Arm.BASELINE][0]["description"]
    assert "DuckDB" in described and "- patrol_minutes DOUBLE" in described
    # The five tables of the sample, and no other.
    assert described.count("\niceberg_readonly.") == 5
    # The metric definitions are what the comparison is about.
    assert "bioguardia_patrol_minutes" not in described


def test_the_prompt_is_the_same_for_every_question_and_names_none() -> None:
    prompt = system_prompt(DATA["reference_date"])
    assert "Today is 2026-12-13." in prompt
    for word in ("patrol", "survival", "zone", "metric", "SQL", "week"):
        assert word not in prompt


def test_the_answer_form_shows_no_words_of_the_code() -> None:
    form = json.dumps(submit_tool()["input_schema"])
    assert "description" not in form and "title" not in form and "server" not in form
    assert set(submit_tool()["input_schema"]["properties"]) == {
        "outcome",
        "tables",
        "missing_days",
        "note",
    }


def test_the_governed_arm_is_the_server_on_the_day_of_the_questions(tmp_path) -> None:
    async def use(arms):
        arm = arms[Arm.GOVERNED]
        return [
            await arm.call("query_metric", REQUEST),
            await arm.call("query_metric", REQUEST | {"start_date": "2020-01-01", "grain": "day"}),
            await arm.call("query_metric", REQUEST | {"metric": "bioguardia_ranger_names"}),
            await arm.call("run_sql", {"sql": "select 1"}),
            await arm.call("query_metric", "not an object"),
        ]

    answered, *refused = _with_arms(tmp_path, use)
    assert not answered.is_error and answered.rule is None
    answer = json.loads(answered.text)
    assert "bioguardia_patrol_minutes" in answer["columns"]
    # On the real clock the data would be stale.
    assert '"stale": false' in answered.text
    assert all(result.is_error and result.text for result in refused)
    assert [result.rule for result in refused] == [
        "time-range-limit",
        "invalid-arguments",
        "unknown-tool",
        None,
    ]


def test_a_failure_of_the_server_is_not_an_answer(tmp_path) -> None:
    def broken(_sql):
        raise ConnectionError("Authorization: Basic abc")

    context = ServerContext(
        sample_catalog(SAMPLE_DIR), Dialect.DUCKDB, broken, lambda: dt.date(2026, 12, 13)
    )

    async def go() -> str:
        async with GovernedArm.open(context, tmp_path / "audit.jsonl") as arm:
            try:
                await arm.call("query_metric", REQUEST)
            except PlatformFailure as exc:
                return str(exc)
        return "an answer"

    assert asyncio.run(go()) == "the server failed"


def test_the_baseline_returns_names_and_plain_values() -> None:
    result = _sql(
        _baseline(),
        "select planted_month, sum(surviving_seedlings) as alive, count(*) as n, null as none,"
        f" 1.5::decimal(4, 2) as d, 'nan'::double as nan from {SURVIVAL}"
        " group by 1 order by 1 limit 1",
    )
    assert not result.is_error
    answer = json.loads(result.text)
    assert answer["columns"] == ["planted_month", "alive", "n", "none", "d", "nan"]
    assert answer["row_count"] == 1
    [[month, alive, n, none, d, nan]] = answer["rows"]
    assert dt.date.fromisoformat(month) and isinstance(alive, int | float) and type(n) is int
    assert (none, d, nan) == (None, 1.5, "nan")


def test_a_result_over_the_row_limit_is_an_error_and_never_cut() -> None:
    limits = Limits(max_rows=10)
    fits = _sql(_baseline(limits), f"select zone_id from {COVERAGE} limit 10")
    assert not fits.is_error and json.loads(fits.text)["row_count"] == 10
    for sql in (f"select zone_id from {COVERAGE} limit 11", f"select zone_id from {COVERAGE}"):
        over = _sql(_baseline(limits), sql)
        assert over.is_error and "more than 10 rows" in over.text and "[" not in over.text


def test_a_slow_query_is_stopped() -> None:
    joined = ", ".join(f"{COVERAGE} as t{n}" for n in range(4))
    slow = _sql(_baseline(Limits(timeout_seconds=0.3)), f"select count(*) from {joined}")
    assert slow.is_error and "stopped after 0.3 seconds" in slow.text


def _on_trino(standin, limits: Limits = Limits()) -> BaselineArm:  # noqa: B008 - frozen
    """As `trino_arms` builds it, on the stand-in."""
    return BaselineArm(
        lambda named: trino_runner(lambda: named(standin.connect()), limits),
        "trino",
        [],
        _trino_mistake,
        limits,
    )


def test_a_large_scan_is_stopped() -> None:
    with trino_standin(Poll(scanned=2_000_000_000)) as standin:
        result = _sql(_on_trino(standin), "select 1")
    assert result.is_error and "read more than 1 GB" in result.text
    assert standin.requests[-1] == "DELETE"


def test_a_result_and_a_failure_from_trino() -> None:
    with trino_standin(Poll(rows=[[1.5]]), Poll(final=True)) as standin:
        assert json.loads(_sql(_on_trino(standin), "select 1").text) == {
            "columns": ["value"],
            "row_count": 1,
            "rows": [[1.5]],
        }
    with trino_standin(Poll(error="GENERIC_INTERNAL_ERROR")) as standin:
        with pytest.raises(PlatformFailure, match="TrinoQueryError"):
            _sql(_on_trino(standin), "select 1")


@pytest.mark.parametrize(
    ("kind", "name", "of_the_model"),
    [
        ("USER_ERROR", "COLUMN_NOT_FOUND", True),
        ("USER_ERROR", "SYNTAX_ERROR", True),
        ("INSUFFICIENT_RESOURCES", "EXCEEDED_LOCAL_MEMORY_LIMIT", True),
        # The next ones would go away at a quieter moment.
        ("INSUFFICIENT_RESOURCES", "CLUSTER_OUT_OF_MEMORY", False),
        ("INSUFFICIENT_RESOURCES", "QUERY_QUEUE_FULL", False),
        ("INSUFFICIENT_RESOURCES", "ADMINISTRATIVELY_PREEMPTED", False),
        ("USER_ERROR", "ADMINISTRATIVELY_KILLED", False),
        ("INTERNAL_ERROR", "NO_NODES_AVAILABLE", False),
        ("EXTERNAL", "ICEBERG_FILESYSTEM_ERROR", False),
    ],
)
def test_whose_mistake_a_trino_error_is(kind, name, of_the_model) -> None:
    error = trino.exceptions.TrinoQueryError(
        {"errorType": kind, "errorName": name, "message": "Words"}
    )
    assert _trino_mistake(error) == (f"{name}: Words" if of_the_model else None)


def test_one_huge_row_is_an_error_too() -> None:
    """5,000 rows can be right, and 3 MB in one row would be sent with every later request."""
    big = _sql(_baseline(), f"select string_agg(zone_id || repeat('x', 99), '') from {COVERAGE}")
    assert big.is_error and "more than 700,000 characters" in big.text and len(big.text) < 200
    assert not _sql(_baseline(), f"select * from {COVERAGE} limit 5000").is_error


def test_an_error_that_quotes_a_huge_value_is_cut() -> None:
    def broken(_sql):
        raise ValueError("x" * 2_000_000)

    arm = BaselineArm(lambda _named: broken, "duckdb", [], str)
    assert _sql(arm, "select 1") == ToolResult("x" * 4_000, is_error=True)


@pytest.mark.parametrize(
    ("arguments", "problem"),
    [
        ({"sql": f"select nothing from {COVERAGE}"}, "mistake: BinderException"),
        ({"sql": "select * from read_csv('/etc/passwd')"}, "full name"),
        ({"sql": f"insert into {COVERAGE} values ('1')"}, "one SELECT"),
        ({"sql": 5}, "as text"),
        ({}, "as text"),
        ("select 1", "as text"),
        ({"sql": "select 1", "limit": 5}, "as text"),
    ],
)
def test_a_mistake_goes_back_to_the_model(arguments, problem) -> None:
    result = asyncio.run(_baseline().call("run_sql", arguments))
    assert result.is_error and problem in result.text and result.rule is None


def test_a_failure_of_the_platform_does_not() -> None:
    def broken(_sql):
        raise ConnectionError("Authorization: Basic abc")

    arm = BaselineArm(lambda _named: broken, "duckdb", [], lambda _exc: None)
    with pytest.raises(PlatformFailure) as error:
        _sql(arm, "select 1")
    assert "Basic" not in str(error.value)


def test_the_descriptions_name_no_other_layer() -> None:
    assert gold_only("One row per zone. From Silver patrols.  Days are\nlocal.") == (
        "One row per zone. Days are local."
    )


# --- the conversation


def _converse(tmp_path, model: Model, limit="5", question="q02", name=Arm.BASELINE):
    async def go(arms):
        with Spending(tmp_path / "spending.jsonl", "dry", "r", Decimal(limit)) as spending:
            api = Api(KEY, spending, model, _no_wait)
            try:
                return await converse(
                    api, arms[name], name, "system", question, QUESTIONS[question]["question"]
                )
            finally:
                await api.close()

    return _with_arms(tmp_path, go)


def test_a_conversation_from_question_to_answer(tmp_path) -> None:
    sql = f"select sum(patrol_minutes) as total from {COVERAGE}"
    model = Model(
        [
            says(thinks("abc"), text("Looking."), uses("run_sql", {"sql": sql})),
            says(uses("submit_answer", {"outcome": "answer"})),
            says(uses("submit_answer", right(QUESTIONS["q02"])), uses("run_sql", {"sql": sql}, 2)),
        ]
    )
    found = _converse(tmp_path, model)
    assert (found.ended, found.error, len(found.requests)) == (Ended.SUBMITTED, None, 3)
    kinds = [step.tool if isinstance(step, Call) else step.text for step in found.steps]
    # The wrong form came back as an error, and nothing ran after the right one.
    assert kinds == ["Looking.", "run_sql", "submit_answer", "submit_answer"]
    assert found.steps[2].is_error and "an answer needs a table" in found.steps[2].result
    assert "abc" not in found.model_dump_json()

    first, second, _ = model.bodies
    assert first["model"] == MODEL and first["output_config"] == {"effort": "medium"}
    assert first["max_tokens"] == 16_000
    # Without it a workspace can choose "us", at 1.1 times the price that the limit counts with.
    assert {body["inference_geo"] for body in model.bodies} == {"global"}
    assert not {"thinking", "tool_choice", "temperature", "fallbacks"} & set(first)
    assert first["messages"] == [{"role": "user", "content": QUESTIONS["q02"]["question"]}]
    # What came before stays as it was, the thinking block included.
    assert second["messages"][0] == first["messages"][0]
    assert second["messages"][1]["content"][0] == thinks("abc")
    [result] = second["messages"][2]["content"]
    assert result["tool_use_id"] == "toolu_1" and not result["is_error"]
    assert result["content"] == found.steps[1].result
    assert {k: first[k] for k in ("system", "tools")} == {k: second[k] for k in ("system", "tools")}


@pytest.mark.parametrize(
    ("answer", "ended"),
    [
        (says(text("It is 5."), stop="end_turn"), Ended.NO_ANSWER),
        (says(REFUSE, stop="max_tokens"), Ended.LIMIT),
        (says(REFUSE, stop="model_context_window_exceeded"), Ended.LIMIT),
        (says(stop="refusal"), Ended.SAFETY),
        (says(REFUSE, stop="something_new"), Ended.ERROR),
        (says(REFUSE), Ended.SUBMITTED),
    ],
)
def test_how_a_conversation_ends(tmp_path, answer, ended) -> None:
    """A call in an answer that was cut is never run."""
    found = _converse(tmp_path, Model([answer]))
    assert found.ended is ended
    assert len(found.requests) == 1
    assert len(found.steps) == (0 if ended in (Ended.LIMIT, Ended.SAFETY, Ended.ERROR) else 1)


def test_a_conversation_has_a_last_request(tmp_path) -> None:
    model = Model([says(uses("run_sql", {"sql": "select 1"}))], again=True)
    found = _converse(tmp_path, model)
    assert (found.ended, len(model.requests)) == (Ended.LIMIT, 20)


def test_another_model_is_charged_at_its_own_rate(tmp_path, monkeypatch) -> None:
    model = "mock-priced-model"
    price = Price(Decimal(0), Decimal(100), Decimal(0), Decimal(0))
    monkeypatch.setattr(pricing, "PRICES", {**pricing.PRICES, model: price})
    with pytest.raises(RunError, match="another model"):
        asyncio.run(_ask_once(tmp_path, Model([says(REFUSE, model=model)])))
    assert _spent(tmp_path) == Decimal("0.01")


async def _ask_once(tmp_path, model: Model, kind: str = "dry"):
    with Spending(tmp_path / "spending.jsonl", kind, "r", Decimal(5)) as spending:
        api = Api(KEY, spending, model, _no_wait)
        try:
            return await api.ask("system", [], [{"role": "user", "content": "question"}])
        finally:
            await api.close()


def _journal(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_an_unpriced_model_blocks_other_paid_calls(tmp_path) -> None:
    model = Model([says(REFUSE, model="mock-unpriced-model")])
    with pytest.raises(RunError, match="unpriced"):
        asyncio.run(_ask_once(tmp_path, model))
    reserved, unknown = _journal(tmp_path / "spending.jsonl")
    assert unknown == {"event": "unknown_charge", "request": reserved["request"]}
    assert _spent(tmp_path) == Decimal(reserved["usd"])
    for kind in ("dry", "full"):
        with pytest.raises(RunError, match="settle"):
            asyncio.run(_ask_once(tmp_path, model, kind))
    assert len(model.requests) == 1


@pytest.mark.parametrize("status", [500, 504, 529, 429])
def test_http_retry_accounting(tmp_path, status) -> None:
    model = Model([fails(status), says(REFUSE)])
    asyncio.run(_ask_once(tmp_path, model))
    entries = _journal(tmp_path / "spending.jsonl")
    assert len(model.requests) == 2
    assert [entry["event"] for entry in entries] == (
        ["reserved", "settled", "reserved", "settled"]
        if status == 429
        else ["reserved", "reserved", "settled"]
    )
    assert _spent(tmp_path) == (
        Decimal("0.003") if status == 429 else Decimal(entries[0]["usd"]) + Decimal("0.003")
    )


def test_an_api_error_is_recorded_without_its_text(tmp_path) -> None:
    found = _converse(tmp_path, Model([says(uses("run_sql", {})), fails(400, "private words")]))
    assert (found.ended, found.error) == (Ended.ERROR, f"API: {BAD_REQUEST}")
    assert len(found.requests) == 1
    assert "private" not in found.model_dump_json()


def test_a_workspace_that_refuses_the_priced_region_stops_the_run(tmp_path) -> None:
    """The API answers 400. It is not asked again in another region, at another price."""
    model = Model([fails(400, "inference_geo: not allowed")], again=True)
    found = _converse(tmp_path, model)
    assert found.ended is Ended.ERROR
    assert "the workspace has to allow inference_geo global" in found.error
    assert [body["inference_geo"] for body in model.bodies] == ["global"]
    assert _spent(tmp_path) == 0


def test_what_is_tried_again(tmp_path) -> None:
    model = Model([fails(529), httpx2.ReadTimeout("slow"), says(REFUSE)])
    assert _converse(tmp_path, model).ended is Ended.SUBMITTED
    assert len(model.requests) == 3
    model = Model([fails(429)], again=True)
    assert _converse(tmp_path, model).ended is Ended.ERROR
    assert len(model.requests) == 3
    model = Model([fails(401)], again=True)
    assert _converse(tmp_path, model).ended is Ended.ERROR
    assert len(model.requests) == 1


# --- the spending limit


def _spent(tmp_path, kind="dry") -> Decimal:
    with Spending(tmp_path / "spending.jsonl", kind, "r", Decimal(5)) as spending:
        return spending.spent


def test_the_limit_stops_before_the_request(tmp_path) -> None:
    """The most one request can cost is over 0.16: 16,000 output tokens at $10 per million."""
    model = Model([says(REFUSE)])
    found = _converse(tmp_path, model, limit="0.16")
    assert (found.ended, found.error) == (Ended.ERROR, "the spending limit")
    assert model.requests == [] and _spent(tmp_path) == 0


def test_the_limit_counts_what_was_spent_before(tmp_path) -> None:
    dear = says(uses("run_sql", {}), output_tokens=16_000)
    found = _converse(tmp_path, Model([dear], again=True), limit="1")
    assert found.error == "the spending limit"
    spent = _spent(tmp_path)
    assert Decimal("0.8") < spent < 1
    model = Model([says(REFUSE)])
    assert _converse(tmp_path, model, limit="1").error == "the spending limit"
    assert model.requests == []


def test_the_cost_of_a_request_is_what_it_used(tmp_path) -> None:
    """1,000 x $2 + 100 x $10 + 5,000 x $0.10 + 400 x $2.50, per million."""
    answer = says(REFUSE, cache_read_input_tokens=5_000, cache_creation_input_tokens=400)
    _converse(tmp_path, Model([answer]))
    assert _spent(tmp_path) == Decimal("0.0045")


def test_a_request_with_an_unknown_end_counts_in_full(tmp_path) -> None:
    _converse(tmp_path, Model([fails(529), httpx2.ReadTimeout("slow"), says(REFUSE)]))
    entries = _journal(tmp_path / "spending.jsonl")
    assert [entry["event"] for entry in entries] == ["reserved"] * 3 + ["settled"]
    # Both the server error and the timeout have unknown billing.
    held = sum(Decimal(entry["usd"]) for entry in entries[:2])
    assert _spent(tmp_path) == held + Decimal("0.003")


def test_a_request_that_was_never_sent_costs_nothing(tmp_path) -> None:
    model = Model([httpx2.ConnectError("no network")], again=True)
    assert _converse(tmp_path, model).error == "API: APIConnectionError"
    assert len(model.requests) == 3 and _spent(tmp_path) == 0
    # A connection that broke later may have been answered, and billed.
    _converse(tmp_path, Model([httpx2.RemoteProtocolError("closed"), says(REFUSE)]))
    assert _spent(tmp_path) > Decimal("0.16")


def test_the_reservation_is_never_below_the_cost(tmp_path) -> None:
    """One token per byte, all written to the cache, and every output token used."""

    def dearest(body) -> httpx2.Response:
        size = len(json.dumps(body, ensure_ascii=False).encode())
        return says(
            REFUSE, input_tokens=0, output_tokens=16_000, cache_creation_input_tokens=size + 2_000
        )

    _converse(tmp_path, Model([dearest]))
    reserved, settled = map(json.loads, (tmp_path / "spending.jsonl").read_text().splitlines())
    assert Decimal(reserved["usd"]) >= Decimal(settled["usd"]) > Decimal("0.16")


def test_the_spending_record(tmp_path) -> None:
    path = tmp_path / "spending.jsonl"
    with Spending(path, "dry", "one", Decimal(1)) as spending:
        spending.settle(spending.reserve(Decimal("0.5")), Decimal("0.2"))
        spending.reserve(Decimal("0.3"))
        with pytest.raises(SpendingLimit):
            spending.reserve(Decimal("0.51"))
        with pytest.raises(RunError, match="another run"), Spending(path, "dry", "x", Decimal(1)):
            pass
    with Spending(path, "full", "two", Decimal(1)) as spending:
        assert spending.spent == 0
    with Spending(path, "dry", "three", Decimal(1)) as spending:
        assert spending.spent == Decimal("0.5")
        # Exactly the limit is allowed.
        spending.reserve(Decimal("0.5"))
    with path.open("a") as file:
        file.write('{"request": 9, "eve')
    with pytest.raises(RunError, match="cannot be read"), Spending(path, "dry", "x", Decimal(1)):
        pass


# --- the run


@pytest.fixture(autouse=True)
def _committed(monkeypatch) -> None:
    """These tests also run while the code is being changed, and in a checkout of one commit."""
    monkeypatch.setattr(runner, "_code", lambda: ("0" * 40, False))
    monkeypatch.setattr(runner, "_same_code", lambda commit: commit == "0" * 40)


def _run(tmp_path, monkeypatch, model: Model, *more: str, kind: str = "dry") -> int:
    monkeypatch.setenv("GOVERNED_METRICS_EVAL_API_KEY", KEY)
    monkeypatch.setattr(
        "harness.api.Api", lambda key, spending: Api(key, spending, model, _no_wait)
    )
    return cli.main([kind, "--max-usd", "5", *more], tmp_path)


def _knows(body) -> httpx2.Response:
    """Gives the expected answer to whatever is asked."""
    asked = body["messages"][0]["content"]
    [question] = [q for q in DATA["questions"] if q["question"] == asked]
    return says(uses("submit_answer", right(question)))


def test_a_dry_run(tmp_path, monkeypatch, capsys) -> None:
    model = Model([_knows], again=True)
    assert _run(tmp_path, monkeypatch, model) == 0
    [path] = [file.parent for file in (tmp_path / "runs").glob("*/run.json")]
    run = load_run(path)
    assert (run.info.kind, run.info.model, run.info.effort) == ("dry", MODEL, "medium")
    assert run.info.questions == list(runner.DRY_QUESTIONS)
    assert run.info.build == DATA["build"]["run_prefix"].split("/")[1]
    assert len(run.info.served_metrics) == 5
    assert (path / "questions.yaml").read_bytes() == qs.QUESTIONS_PATH.read_bytes()
    sheet = json.loads((path / "scores.json").read_text())
    assert len(sheet["conversations"]) == 10
    assert {c["verdict"] for c in sheet["conversations"]} <= {"correct", "refused"}
    # Which arm goes first alternates.
    first = ["run_sql" not in [t["name"] for t in body["tools"]] for body in model.bodies]
    assert first == [True, False, False, True] * 2 + [True, False]
    out = capsys.readouterr().out
    # Ten requests at 0.003, and thirty questions in two arms.
    assert "0.0300 USD" in out and "0.18 USD" in out

    assert _run(tmp_path, monkeypatch, model, "--resume", path.name) == 1
    assert "is complete" in capsys.readouterr().err


def test_a_run_goes_on_where_it_stopped(tmp_path, monkeypatch, capsys) -> None:
    model = Model([_knows, _knows, _knows, fails(400), _knows], again=True)
    assert _run(tmp_path, monkeypatch, model) == 1
    [path] = [file.parent for file in (tmp_path / "runs").glob("*/run.json")]
    assert capsys.readouterr().err == (
        f"run.py: stopped at q03 governed: API: {BAD_REQUEST}. Go on with --resume {path.name}\n"
    )
    assert len(load_run(path).transcripts) == 3
    # As CI checks it, should somebody commit the stopped run.
    assert json.loads((path / "scores.json").read_text()) == score_sheet(load_run(path))
    assert [file.name for file in (path / "failed").iterdir()] == ["q03.governed.1.json"]
    before = {file: file.read_bytes() for file in (path / "transcripts").iterdir()}

    assert _run(tmp_path, monkeypatch, model, "--resume", path.name) == 0
    assert len(model.requests) == 11
    assert all(file.read_bytes() == content for file, content in before.items())
    assert json.loads((path / "scores.json").read_text())["failed_attempts"] == 1


def test_an_unpriced_run_goes_on_once_it_is_settled(tmp_path, monkeypatch, capsys) -> None:
    model = Model([fails(504), says(REFUSE, model="mock-unpriced-model"), _knows], again=True)
    assert _run(tmp_path, monkeypatch, model) == 1
    runs = tmp_path / "runs"
    [path] = [file.parent for file in runs.glob("*/run.json")]
    assert f"request 2 of {path.name} has an unknown charge" in capsys.readouterr().out
    kept, reserved, _ = _journal(runs / "spending.jsonl")
    [failed] = load_run(path).failed
    assert failed.unpriced.model == "mock-unpriced-model"
    assert (failed.unpriced.request, failed.unpriced.usage.input_tokens) == (2, 1_000)
    assert failed.unpriced.reserved_usd == Decimal(reserved["usd"])
    # The two are told apart: only the server error's reservation stays for good.
    assert failed.retained_usd == Decimal(kept["usd"])
    sheet = score_sheet(load_run(path))
    assert sheet["unpriced_charge"] is True
    assert Decimal(sheet["cost_usd"]) == Decimal(kept["usd"]) + Decimal(reserved["usd"])
    assert _run(tmp_path, monkeypatch, model, "--resume", path.name) == 1
    assert "run.py settle" in capsys.readouterr().err
    assert len(model.requests) == 2

    assert cli.main(["settle", str(path), "--request", "2", "--usd", "0.6"], tmp_path) == 0
    assert _run(tmp_path, monkeypatch, model, "--resume", path.name) == 0
    sheet = json.loads((path / "scores.json").read_text())
    assert "unpriced_charge" not in sheet
    assert Decimal(sheet["cost_usd"]) == Decimal(kept["usd"]) + Decimal("0.630")
    alone = shutil.copytree(path, tmp_path / "export" / path.name)
    assert score_sheet(load_run(alone)) == sheet


def test_an_unknown_charge_blocks_even_when_its_tokens_cannot_be_read(tmp_path) -> None:
    broken = says(REFUSE, model="mock-unpriced-model", input_tokens=-1)
    with pytest.raises(ValueError):
        asyncio.run(_ask_once(tmp_path, Model([broken])))
    assert [e["event"] for e in _journal(tmp_path / "spending.jsonl")] == [
        "reserved",
        "unknown_charge",
    ]


@pytest.mark.parametrize("interrupted", [False, True])
def test_a_record_that_holds_a_key_leaves_its_cost(
    tmp_path, monkeypatch, capsys, interrupted
) -> None:
    key = "sk-ant-" + "api03-not-a-real-key"
    last = ValueError("broken") if interrupted else says(text(key), stop="end_turn")
    model = Model([fails(504), says(text(key), uses("run_sql", {})), last])
    if interrupted:
        ask = Api.ask

        async def breaks(api, *args):
            if len(model.requests) == 2:
                raise ValueError("the first error")
            return await ask(api, *args)

        monkeypatch.setattr(Api, "ask", breaks)
    assert _run(tmp_path, monkeypatch, model) == 1
    # The error that stopped the run is the one that is shown.
    assert ("the first error" if interrupted else "was not written") in capsys.readouterr().err
    runs = tmp_path / "runs"
    [path] = [file.parent for file in runs.glob("*/run.json")]
    [failed] = load_run(path).failed
    assert (failed.requests, failed.steps) == ([], [])
    assert not load_run(path).transcripts
    booked = {e["request"]: Decimal(e["usd"]) for e in _journal(runs / "spending.jsonl")}
    assert _total(path) == sum(booked.values()) == failed.booked_usd
    assert failed.retained_usd == booked[1]
    assert not any(key in file.read_text() for file in runs.rglob("*") if file.is_file())


def _total(path) -> Decimal:
    return Decimal(json.loads((path / "scores.json").read_text())["cost_usd"])


@pytest.mark.parametrize("error", [asyncio.CancelledError, RunError, ValueError])
def test_an_interrupted_conversation_keeps_its_cost(tmp_path, monkeypatch, error) -> None:
    ask = Api.ask
    calls = 0

    async def interrupt(api, *args):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise error("private diagnostic")
        return await ask(api, *args)

    monkeypatch.setattr(Api, "ask", interrupt)
    model = Model([fails(504), says(uses("submit_answer", {}))])
    if error is asyncio.CancelledError:
        with pytest.raises(asyncio.CancelledError):
            _run(tmp_path, monkeypatch, model)
    else:
        assert _run(tmp_path, monkeypatch, model) == 1
    runs = tmp_path / "runs"
    [path] = [file.parent for file in runs.glob("*/run.json")]
    [failed] = load_run(path).failed
    assert failed.ended == Ended.ERROR
    assert len(failed.requests) == len(failed.steps) == 1
    assert "private diagnostic" not in failed.model_dump_json()

    def check_total():
        entries = _journal(runs / "spending.jsonl")
        booked = {entry["request"]: Decimal(entry["usd"]) for entry in entries if "usd" in entry}
        score = json.loads((path / "scores.json").read_text())
        assert Decimal(score["cost_usd"]) == sum(booked.values())
        return booked

    assert len(check_total()) == 2
    assert _run(tmp_path, monkeypatch, Model([_knows], again=True), "--resume", path.name) == 0
    assert len(check_total()) == 12
    assert len(load_run(path).failed) == 1


class _Interrupts(Model):
    """Ctrl+C once the request is sent and no answer has come."""

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        await request.aread()
        self.requests.append(request)
        signal.raise_signal(signal.SIGINT)
        await asyncio.sleep(5)
        raise AssertionError("the request was not cancelled")


def test_ctrl_c_during_a_request_keeps_its_reservation(tmp_path, monkeypatch, capsys) -> None:
    model = _Interrupts([])
    # A shell starts its background jobs with Ctrl+C ignored, and Python then leaves it so.
    before = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        assert _run(tmp_path, monkeypatch, model) == 1
    finally:
        signal.signal(signal.SIGINT, before)
    assert "stopped by hand" in capsys.readouterr().err
    runs = tmp_path / "runs"
    [path] = [file.parent for file in runs.glob("*/run.json")]
    [reserved] = _journal(runs / "spending.jsonl")
    assert (len(model.requests), reserved["event"]) == (1, "reserved")
    [failed] = load_run(path).failed
    assert (failed.ended, failed.requests) == (Ended.ERROR, [])
    assert failed.retained_usd == Decimal(reserved["usd"])
    sheet = json.loads((path / "scores.json").read_text())
    assert Decimal(sheet["cost_usd"]) == Decimal(reserved["usd"])
    assert _run(tmp_path, monkeypatch, Model([_knows], again=True), "--resume", path.name) == 0


def test_a_run_can_pause_after_its_first_question(tmp_path, monkeypatch, capsys) -> None:
    """To look at it before the rest is paid for. The first answers stay."""
    model = Model([_knows], again=True)
    assert _run(tmp_path, monkeypatch, model, "--pause-after", "1") == 1
    [path] = [file.parent for file in (tmp_path / "runs").glob("*/run.json")]
    assert capsys.readouterr().err == (
        f"run.py: paused after 1 question, as asked. Go on with --resume {path.name}\n"
    )
    assert set(load_run(path).transcripts) == {("q01", Arm.GOVERNED), ("q01", Arm.BASELINE)}
    assert not (path / "failed").exists()
    assert json.loads((path / "scores.json").read_text()) == score_sheet(load_run(path))
    assert "it is not complete" in "; ".join(publishing_problems(load_run(path)))
    before = {file: file.read_bytes() for file in (path / "transcripts").iterdir()}

    # Pausing at the same place again asks nothing.
    assert _run(tmp_path, monkeypatch, model, "--resume", path.name, "--pause-after", "1") == 1
    assert len(model.requests) == 2

    assert _run(tmp_path, monkeypatch, model, "--resume", path.name) == 0
    assert len(model.requests) == 10
    asked = [body["messages"][0]["content"] for body in model.bodies[2:]]
    assert QUESTIONS["q01"]["question"] not in asked
    assert all(file.read_bytes() == content for file, content in before.items())


def test_a_pause_past_the_last_question_is_none(tmp_path, monkeypatch) -> None:
    model = Model([_knows], again=True)
    assert _run(tmp_path, monkeypatch, model, "--pause-after", "5") == 0


@pytest.mark.parametrize("number", ["0", "-1", "one"])
def test_a_pause_is_after_a_whole_question(tmp_path, monkeypatch, number) -> None:
    model = Model([_knows], again=True)
    with pytest.raises(SystemExit):
        _run(tmp_path, monkeypatch, model, "--pause-after", number)
    assert model.requests == []


def test_a_run_does_not_go_on_with_other_code_or_questions(tmp_path, monkeypatch, capsys) -> None:
    _run(tmp_path, monkeypatch, Model([_knows, fails(400)]))
    [path] = [file.parent for file in (tmp_path / "runs").glob("*/run.json")]
    monkeypatch.setattr(runner, "system_prompt", lambda _: "Other rules.")
    model = Model([_knows], again=True)
    assert _run(tmp_path, monkeypatch, model, "--resume", path.name) == 1
    assert capsys.readouterr().err.endswith("because this changed: prompt_sha256\n")
    assert model.requests == []


# --- the full run's data, without Trino


def _fake_trino(monkeypatch, tmp_path, snapshots) -> None:
    """The manifests are the sample's, from the same build. No query leaves this process."""
    monkeypatch.setenv("GOVERNED_METRICS_MANIFEST_DIR", str(SAMPLE_DIR))
    monkeypatch.setenv("GOVERNED_METRICS_TRINO_DIR", str(write_credentials(tmp_path / "trino")))

    def run(sql: str) -> list[tuple]:
        for name, snapshot in snapshots.items():
            if f'{name.replace(".", '."')}$snapshots"' in sql:
                return [(snapshot,)]
        assert "iceberg_readonly.information_schema.columns" in sql
        return [(name, "zone_id", "varchar") for name in snapshots]

    monkeypatch.setattr(data, "trino_runner", lambda _connect: run)


def test_the_full_run_reads_the_twelve_tables_on_trino(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(record, "_kept_out", set())
    _fake_trino(monkeypatch, tmp_path, DATA["build"]["snapshots"])

    async def go() -> tuple[int, str]:
        async with data.trino_arms(DATA, tmp_path / "audit.jsonl") as (catalog, arms):
            return len(catalog.metrics), arms[Arm.BASELINE].tools[0]["description"]

    metrics, described = asyncio.run(go())
    assert metrics == 21
    assert "Trino SQL" in described and described.count("\niceberg_readonly.") == 12
    assert PASSWORD in record._kept_out


def test_the_full_run_does_not_start_on_other_tables(tmp_path, monkeypatch) -> None:
    [name, *_] = snapshots = dict(DATA["build"]["snapshots"])
    _fake_trino(monkeypatch, tmp_path, snapshots | {name: "1"})

    async def go() -> None:
        async with data.trino_arms(DATA, tmp_path / "audit.jsonl"):
            pytest.fail("the run was started")

    with pytest.raises(RunError, match=f"were read from: {name}$"):
        asyncio.run(go())


@pytest.mark.parametrize("kind", ["dry", "full"])
def test_a_run_needs_committed_code(tmp_path, monkeypatch, capsys, kind) -> None:
    _fake_trino(monkeypatch, tmp_path, DATA["build"]["snapshots"])
    monkeypatch.setattr(runner, "_code", lambda: ("0" * 40, True))
    model = Model([_knows], again=True)
    assert _run(tmp_path, monkeypatch, model, kind=kind) == 1
    assert "commit first" in capsys.readouterr().err
    assert model.requests == [] and not (tmp_path / "runs").exists()


def test_what_counts_as_the_same_code(tmp_path, monkeypatch) -> None:
    """Committing a run between a stop and its resume is not a change; anything else is."""
    monkeypatch.undo()
    monkeypatch.setattr(runner, "ROOT", tmp_path)

    def commit(name: str) -> str:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name)
        assert runner._code()[1] is not name.startswith("evals/runs/")
        runner._git("add", "-A")
        runner._git(*who, "commit", "-q", "-m", name)
        return runner._code()[0]

    who = ("-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false")
    runner._git("init", "-q")
    runner._git(*who, "commit", "-q", "--allow-empty", "-m", "start")
    first = commit("evals/harness/code.py")
    commit("evals/runs/one/run.json")
    assert runner._same_code(first)
    commit("src/other.py")
    assert not runner._same_code(first)


@pytest.mark.parametrize("limit", ["0", "-1", "5.01"])
def test_the_limit_is_at_most_what_was_approved(tmp_path, monkeypatch, capsys, limit) -> None:
    model = Model([_knows], again=True)
    assert _run(tmp_path, monkeypatch, model, "--max-usd", limit) == 1
    assert "at most 5 USD" in capsys.readouterr().err
    assert model.requests == [] and not (tmp_path / "runs").exists()


def test_a_run_on_another_build_does_not_start(tmp_path, monkeypatch, capsys) -> None:
    other = qs.QUESTIONS_PATH.read_text().replace("runs/20261224T", "runs/20270101T")
    file = tmp_path / "questions.yaml"
    file.write_text(other)
    monkeypatch.setattr(qs, "QUESTIONS_PATH", file)
    model = Model([_knows], again=True)
    assert _run(tmp_path, monkeypatch, model) == 1
    assert "the answers are for 20270101T" in capsys.readouterr().err
    assert model.requests == []


@pytest.mark.parametrize(
    ("question", "table"),
    [(q, t) for q in runner.DRY_QUESTIONS for t in QUESTIONS[q].get("tables", [])],
    ids=lambda value: value if isinstance(value, str) else value["sql"],
)
def test_the_dry_run_questions_have_the_same_answer_on_the_sample(question, table) -> None:
    """The SQL behind each answer, through the baseline's own guard and runner."""
    conn = load_tables(SAMPLE_DIR, read_info(SAMPLE_DIR))
    sql = guarded(qs.load_sql()[table["sql"]], "trino", DATA["build"]["snapshots"].keys(), 5_000)
    rows = duckdb_runner(conn)(sqlglot.transpile(sql, read="trino", write="duckdb")[0])
    assert len(rows) == len(table["rows"])
    for expected, found in zip(table["rows"], rows, strict=True):
        for want, got in zip(expected, found, strict=True):
            number = isinstance(want, int | float)
            assert (float(got) == pytest.approx(want, rel=1e-6)) if number else got == want
