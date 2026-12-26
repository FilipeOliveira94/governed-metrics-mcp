"""GMM-16: the API key and the Trino password appear in no output, error or file."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import pathlib
import re
import subprocess
import sys
from decimal import Decimal

import httpx2
import pytest
import run as cli
from fixtures.model_standin import MODEL, Model, fails, says, text, uses
from harness import api as api_module
from harness import record, runner
from harness.api import Api
from harness.credentials import KEY_VARIABLE, take_key
from harness.record import RunError, keep_out, redacted, write_text
from harness.spending import Spending

ROOT = pathlib.Path(__file__).parent.parent
# Not in the form of a real key, so only the registered value can catch it.
KEY = 'fake"key/with\\odd-characters-0123456789'
REFUSE = uses("submit_answer", {"outcome": "refuse"})


@pytest.fixture(autouse=True)
def _nothing_registered(monkeypatch):
    monkeypatch.setattr(record, "_kept_out", set())


# --- reading it


def test_the_key_is_taken_out_of_the_environment() -> None:
    environ = {
        KEY_VARIABLE: f" {KEY}\n",
        "ANTHROPIC_API_KEY": "another",
        "ANTHROPIC_AUTH_TOKEN": "another",
        "ANTHROPIC_BASE_URL": "https://elsewhere.example",
        "ANTHROPIC_CUSTOM_HEADERS": "x: y",
        "ANTHROPIC_LOG": "debug",
        "PATH": "/bin",
    }
    assert take_key(environ) == KEY
    assert environ == {"PATH": "/bin"}
    assert redacted(f"x {KEY} y") == "x [removed] y"
    assert logging.getLogger("anthropic").level == logging.WARNING


@pytest.mark.parametrize("value", [None, "", "  ", "two words that are long enough", "short"])
def test_without_a_key_there_is_no_run(value) -> None:
    environ = {"ANTHROPIC_API_KEY": KEY} | ({} if value is None else {KEY_VARIABLE: value})
    with pytest.raises(RunError, match=KEY_VARIABLE) as error:
        take_key(environ)
    assert not value or not value.strip() or value not in str(error.value)


def test_the_command_exits_before_any_request_or_file(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.delenv(KEY_VARIABLE, raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.setattr(runner, "make_run", lambda *_: pytest.fail("a run was started"))
    assert cli.main(["dry", "--max-usd", "1"], tmp_path) == 1
    assert KEY_VARIABLE in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


def test_the_limit_is_not_optional(capsys) -> None:
    for wrong in ([], ["--max-usd", "a lot"], ["--max-usd", "nan"], ["--max-usd", "inf"]):
        with pytest.raises(SystemExit):
            cli.main(["dry", *wrong])
    assert "Traceback" not in capsys.readouterr().err


# --- sending it


def _ask(model: Model, tmp_path) -> None:
    async def ask() -> None:
        with Spending(tmp_path / "spending.jsonl", "dry", "r", Decimal(5)) as spending:
            client = Api(KEY, spending, model)
            try:
                await client.ask("system", [], [{"role": "user", "content": "?"}])
            finally:
                await client.close()

    asyncio.run(ask())


def test_the_key_goes_to_one_address(tmp_path, monkeypatch) -> None:
    """Whatever the environment says when the client is made."""
    for name, value in {
        "ANTHROPIC_BASE_URL": "https://elsewhere.example",
        "ANTHROPIC_API_KEY": "another",
        "HTTPS_PROXY": "http://proxy.example:1",
        "ALL_PROXY": "http://proxy.example:1",
    }.items():
        monkeypatch.setenv(name, value)
    model = Model([says(text("."), stop="end_turn")])
    _ask(model, tmp_path)
    [request] = model.requests
    assert request.url == "https://api.anthropic.com/v1/messages"
    sent = " ".join(request.headers.values())
    assert KEY in sent and "another" not in sent


def test_a_redirect_is_not_followed(tmp_path) -> None:
    moved = httpx2.Response(307, headers={"location": "https://elsewhere.example/v1/messages"})
    model = Model([moved, says(text("."), stop="end_turn")])
    with pytest.raises(api_module.ApiFailure, match="307"):
        _ask(model, tmp_path)
    assert [request.url.host for request in model.requests] == ["api.anthropic.com"]


# --- keeping it out


def _run(tmp_path, monkeypatch, answers, again=True) -> int:
    """The whole command, with the key planted in what the API answers."""
    monkeypatch.setenv(KEY_VARIABLE, KEY)
    model = Model(answers, again)

    async def no_wait(_: float) -> None: ...

    monkeypatch.setattr(api_module, "Api", lambda key, spending: Api(key, spending, model, no_wait))
    monkeypatch.setattr(runner, "_code", lambda: ("0" * 40, False))
    return cli.main(["dry", "--max-usd", "5"], tmp_path)


def _holds_the_key(tmp_path, capsys, caplog) -> list[str]:
    """Where the key can be read, in any of the ways it could be written."""
    out, err = capsys.readouterr()
    places = {"stdout": out, "stderr": err, "log": caplog.text}
    places |= {str(f): f.read_text() for f in tmp_path.rglob("*") if f.is_file()}
    forms = {KEY, json.dumps(KEY)[1:-1], repr(KEY)[1:-1]}
    return [name for name, content in places.items() if any(form in content for form in forms)]


def _explodes(_body) -> httpx2.Response:
    raise RuntimeError(f"a library quoted {KEY}")


PLANTED = {
    "an API error": [fails(400, f"bad key {KEY}")],
    "an API error that is tried again": [fails(529, f"bad key {KEY}")],
    "a request id": [fails(400, "no", **{"request-id": f"req_{KEY.encode().hex()} {KEY}"})],
    "a connection error": [httpx2.ConnectError(f"cannot send {KEY}")],
    "an exception inside the SDK": [_explodes],
    "the model's text": [says(text(KEY), REFUSE)],
    "a submission": [says(uses("submit_answer", {"outcome": "refuse", "note": KEY}))],
    "a tool call and its result": [
        says(uses("run_sql", {"sql": f"select '{KEY}' as \"{KEY}\""})),
        says(uses("query_metric", {"metric": KEY})),
        says(REFUSE),
    ],
}


@pytest.mark.parametrize("where", PLANTED)
def test_a_planted_key_is_nowhere(where, tmp_path, monkeypatch, capsys, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    status = _run(tmp_path, monkeypatch, PLANTED[where])
    assert status == 1
    assert _holds_the_key(tmp_path, capsys, caplog) == []
    assert KEY_VARIABLE not in os.environ


@pytest.mark.parametrize(
    "where", ["the model's text", "a submission", "a tool call and its result"]
)
def test_the_check_above_finds_a_key(where, tmp_path, monkeypatch, capsys, caplog) -> None:
    """The control: with the guard off, the same plants do show up."""
    monkeypatch.setattr(record, "redacted", lambda text: text)
    _run(tmp_path, monkeypatch, PLANTED[where])
    assert _holds_the_key(tmp_path, capsys, caplog)


@pytest.mark.parametrize("guarded", [True, False])
def test_an_unexpected_exception(guarded, tmp_path, monkeypatch, capsys, caplog) -> None:
    """With its control: the traceback does quote the key when nothing removes it."""

    async def broken(*_: object) -> None:
        raise RuntimeError(f"a library quoted {KEY!r}") from ValueError(KEY)

    monkeypatch.setattr(runner, "converse", broken)
    if not guarded:
        monkeypatch.setattr(cli, "redacted", lambda text: text)
    assert _run(tmp_path, monkeypatch, []) == 1
    assert bool(_holds_the_key(tmp_path, capsys, caplog)) is not guarded


def test_every_secret_is_refused_as_json_writes_it(tmp_path) -> None:
    keep_out('pass"wörd\\1')
    for content in ('a pass"wörd\\1 b', json.dumps('pass"wörd\\1'), '{"a": "pass\\"wörd\\\\1"}'):
        with pytest.raises(RunError) as error:
            write_text(tmp_path / "a.md", content)
        assert "wörd" not in str(error.value)
        assert not (tmp_path / "a.md").exists()


# --- CI


def test_a_real_process_without_a_key_makes_no_connection(tmp_path) -> None:
    """The command as a person runs it, in an environment with every other credential."""
    code = (
        "import socket, sys\n"
        "def no(*a, **k): sys.exit('the network was used')\n"
        "socket.socket.connect = no; socket.create_connection = no; socket.getaddrinfo = no\n"
        "sys.path.insert(0, 'evals')\n"
        "import run\n"
        "assert run.main(['score', 'tests/fixtures/eval_run']) == 0\n"
        "sys.exit(run.main(['dry', '--max-usd', '1']) + 40)\n"
    )
    before = (ROOT / "tests/fixtures/eval_run/scores.json").read_bytes()
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code],
        cwd=ROOT,
        env={"PATH": os.environ["PATH"], "ANTHROPIC_API_KEY": KEY, "HOME": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert (done.returncode, KEY_VARIABLE in done.stderr) == (41, True), done.stderr
    assert (ROOT / "tests/fixtures/eval_run/scores.json").read_bytes() == before


def test_the_tests_and_ci_have_no_key() -> None:
    assert KEY_VARIABLE not in os.environ
    for workflow in (ROOT / ".github/workflows").glob("*.yml"):
        content = workflow.read_text(encoding="utf-8")
        assert KEY_VARIABLE not in content and "ANTHROPIC" not in content
        assert not re.search(r"evals/run\.py (dry|full)|eval-dry-run", content)


def test_the_model_under_test() -> None:
    assert api_module.MODEL == MODEL
    assert api_module.EFFORT == "medium"
