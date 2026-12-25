"""GMM-10: one line per tool call, and nothing the client typed or the data holds in it.

A raw JSON-RPC client talks to a server subprocess, because the SDK's client would refuse to send
the malformed calls, and stderr has to be the real one.
"""

from __future__ import annotations

import ast
import contextlib
import errno
import fcntl
import json
import logging
import multiprocessing
import os
import pathlib
import re
import stat
import subprocess
import sys
import time

import pytest
from fixtures.audited_server import FILE_SIZE_VARIABLE, LOG_VARIABLE, SECRET_VARIABLE
from fixtures.published import BUILD_ID
from fixtures.query import ARGUMENTS, NAME

import governed_metrics_mcp
from governed_metrics_mcp.policy.allowlist import Dimension
from governed_metrics_mcp.policy.audit import RULES, AuditError, AuditLog
from governed_metrics_mcp.server.stderr_log import PlacesOnlyFormatter

TESTS_DIR = pathlib.Path(__file__).parent
METRIC = ARGUMENTS["metric"]
SECRET = "hunter2-Zx9"  # noqa: S105
# Typed by the client in a name or a value. In the allowlist nowhere, and in no fixture.
TYPED = "Maria Quintanilha"
DAY = "2041-07-19"
LEGACY, MODERN = "2025-06-18", "2026-07-28"


class Session:
    """A JSON-RPC client that sends whatever it is told to."""

    def __init__(self, process: subprocess.Popen, version: str) -> None:
        self.process, self.version, self.last_id = process, version, 0
        if version == LEGACY:
            client = {"name": TYPED, "version": "1"}
            params = {"protocolVersion": LEGACY, "capabilities": {}, "clientInfo": client}
            self.receive(self.send("initialize", params))
            self.send("notifications/initialized", notification=True)

    def send(self, method: str, params: dict | None = None, notification: bool = False) -> int:
        message = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notification:
            self.last_id += 1
            message["id"] = self.last_id
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()
        return self.last_id

    def receive(self, request_id: int) -> dict:
        answer = json.loads(self.process.stdout.readline())
        assert answer["id"] == request_id
        return answer

    def call(self, **params) -> dict:
        if self.version == MODERN:
            prefix = "io.modelcontextprotocol/"
            params["_meta"] = {
                f"{prefix}protocolVersion": MODERN,
                f"{prefix}clientInfo": {"name": TYPED, "version": "1"},
                f"{prefix}clientCapabilities": {},
            }
        return self.receive(self.send("tools/call", params))


@contextlib.contextmanager
def serve(folder: pathlib.Path, version: str = LEGACY, **env: str):
    """A session with a new server that logs to `folder/audit.jsonl`, its stderr beside it."""
    environment = {
        "PYTHONPATH": str(TESTS_DIR),
        "PATH": os.environ["PATH"],
        LOG_VARIABLE: str(folder / "audit.jsonl"),
        SECRET_VARIABLE: SECRET,
    }
    with subprocess.Popen(  # noqa: S603
        [sys.executable, "-m", "fixtures.audited_server"],
        env=environment | env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        # A pipe, because FILE_SIZE_VARIABLE would limit a file too.
        stderr=subprocess.PIPE,
        text=True,
    ) as process:
        try:
            yield Session(process, version)
            process.stdin.close()
            assert process.wait(30) == 0
        finally:
            process.kill()
            (folder / "stderr.txt").write_text(process.stderr.read())


def entries(folder: pathlib.Path) -> list[dict]:
    return [json.loads(line) for line in (folder / "audit.jsonl").read_text().splitlines()]


def ask(**changes) -> dict:
    return {"name": NAME, "arguments": ARGUMENTS | changes}


def fail(mode: str) -> dict:
    return {"name": "fail", "arguments": {"mode": mode, "day": DAY}}


def expected(tool=None, outcome="refused", rule=None, unlisted=(), **names) -> dict:
    return {
        "tool": tool,
        "metric": None,
        "dimensions": [],
        "grain": None,
        "unlisted": list(unlisted),
        "outcome": outcome,
        "rule": rule,
        "build": BUILD_ID,
    } | names


def asked(outcome="refused", rule=None, unlisted=(), **names) -> dict:
    return expected(NAME, outcome, rule, unlisted, **({"metric": METRIC, "grain": "hour"} | names))


def zone_filter(value: str) -> dict:
    return {"field": "zone__reserve_name", "operator": "in", "values": [value]}


# What is sent, what the client's answer must contain, and the line it leaves. The answer's text
# proves that the call reached the server and took the path the case is about.
CALLS = {
    "answered": (ask(), '["2026-12-01T08:00:00",45.5]', asked("answered")),
    "whole_range": (
        ask(grain="whole_range"),
        '"rows":[[117.5]]',
        asked("answered", grain="whole_range"),
    ),
    # The value matches nothing, so the answer repeats it.
    "filter_value": (
        ask(filters=[zone_filter(TYPED)]),
        f'"unknown_values":[{{"field":"zone__reserve_name","values":["{TYPED}"]}}]',
        asked("answered"),
    ),
    "list_metrics": (
        {"name": "list_metrics", "arguments": {}},
        METRIC,
        expected("list_metrics", "answered"),
    ),
    "explain_metric": (
        ask() | {"name": "explain_metric"},
        "SELECT",
        expected("explain_metric", "answered", metric=METRIC, grain="hour"),
    ),
    "repeated_dimension": (
        ask(dimensions=["zone__zone_code"] * 5),
        "Send each dimension once",
        asked(rule="repeated-dimension", dimensions=["zone__zone_code"]),
    ),
    "refused_filter_value": (
        ask(filters=[zone_filter("{{ x }}")]),
        "{{ x }}",
        asked(rule="invalid-arguments"),
    ),
    "limit": (
        ask(start_date="2026-01-01"),
        "The range is 347 days",
        asked(rule="time-range-limit"),
    ),
    "unknown_metric": (
        ask(metric=TYPED),
        TYPED,
        asked(rule="invalid-arguments", unlisted=["metric"], metric=None),
    ),
    "unknown_dimension": (
        ask(dimensions=["zone__zone_type", TYPED]),
        TYPED,
        asked(rule="invalid-arguments", unlisted=["dimensions"], dimensions=["zone__zone_type"]),
    ),
    "unknown_grain": (
        ask(grain=TYPED),
        TYPED,
        asked(rule="invalid-arguments", unlisted=["grain"], grain=None),
    ),
    "names_of_other_types": (
        ask(metric={TYPED: 1}, dimensions=TYPED, grain=[TYPED]),
        TYPED,
        expected(NAME, rule="invalid-arguments", unlisted=["metric", "dimensions", "grain"]),
    ),
    "bad_date": (ask(start_date=f"' OR '{TYPED}"), TYPED, asked(rule="invalid-arguments")),
    "unknown_argument": (ask(**{TYPED: SECRET}), TYPED, asked(rule="invalid-arguments")),
    "unknown_tool": (
        {"name": TYPED, "arguments": ARGUMENTS},
        f"Unknown tool: {TYPED}",
        expected(rule="unknown-tool", unlisted=["tool"], metric=METRIC, grain="hour"),
    ),
    "arguments_not_an_object": (
        {"name": NAME, "arguments": TYPED},
        "Invalid request parameters",
        expected(NAME, rule="invalid-request"),
    ),
    "no_tool_name": (
        {"arguments": {"metric": TYPED}},
        "Invalid request parameters",
        expected(rule="invalid-request", unlisted=["metric"]),
    ),
    "forged_state": (
        ask() | {"requestState": TYPED},
        "Invalid or expired requestState",
        asked(rule="invalid-request"),
    ),
    "crash": (fail("crash"), "Error executing tool fail", expected("fail", "failed")),
    "metricflow_error": (
        fail("metricflow"),
        "Error executing tool fail",
        expected("fail", "failed"),
    ),
    "warning": (fail("warn"), "warned", expected("fail", "answered")),
    "tool_error": (fail("tool-error"), SECRET, expected("fail", "failed")),
    "rule_not_in_the_list": (
        fail("unknown-rule"),
        DAY,
        expected("fail", rule="other"),
    ),
}


@pytest.fixture(scope="module", params=[LEGACY, MODERN])
def run(request, tmp_path_factory):
    """Every call of CALLS against one server: the answers by case, and the server's folder."""
    folder = tmp_path_factory.mktemp("audit")
    with serve(folder, request.param) as session:
        answers = {
            case: json.dumps(session.call(**sent), ensure_ascii=False, separators=(",", ":"))
            for case, (sent, _, _) in CALLS.items()
        }
    return answers, folder


def test_each_call_leaves_one_line_with_its_names_and_outcome(run) -> None:
    answers, folder = run
    assert {case: text in answers[case] for case, (_, text, _) in CALLS.items()} == dict.fromkeys(
        CALLS, True
    ), answers

    lines = entries(folder)
    for line in lines:
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", line.pop("time"))
        duration = line.pop("duration_ms")
        assert isinstance(duration, int) and 0 <= duration < 60_000
    assert dict(zip(CALLS, lines, strict=True)) == {
        case: line for case, (_, _, line) in CALLS.items()
    }


def test_no_value_row_sql_or_secret_reaches_the_log_or_stderr(run) -> None:
    answers, folder = run
    # Each planted string did reach the server: it is in an answer, or the crash that holds it ran.
    assert TYPED in answers["unknown_metric"]
    assert SECRET in answers["tool_error"]
    log, stderr = (folder / "audit.jsonl").read_text(), (folder / "stderr.txt").read_text()
    for planted in (TYPED, "Quintanilha", SECRET, DAY, "2026-11-30", ",45.5]", "{{", "SELECT"):
        assert planted not in log
        assert planted not in stderr


def test_stderr_still_says_what_failed_and_where(run) -> None:
    stderr = (run[1] / "stderr.txt").read_text()
    assert re.search(r"RuntimeError: .*audited_server\.py:\d+ in fail", stderr)
    assert re.search(r"ValueError: .*audited_server\.py:\d+ in fail", stderr)
    assert re.search(r"UnableToSatisfyQueryError: .*engine\.py:\d+ in compile_sql", stderr)
    assert re.search(r"WARNING UserWarning audited_server\.py:\d+ \(text left out\)", stderr)


def test_the_parts_of_an_exception_group_are_named_without_their_text() -> None:
    group = ExceptionGroup(SECRET, [ValueError(SECRET), KeyError(SECRET)])
    record = logging.LogRecord("n", logging.ERROR, "/x/y.py", 1, SECRET, None, (None, group, None))
    text = PlacesOnlyFormatter().format(record)
    assert [line.split(":")[0].strip() for line in text.splitlines()[1:]] == [
        "ExceptionGroup",
        "ValueError",
        "KeyError",
    ]
    assert SECRET not in text


ENVELOPE = "io.modelcontextprotocol/"


@pytest.mark.parametrize(
    ("version", "meta"),
    [
        (LEGACY, {f"{ENVELOPE}protocolVersion": MODERN}),
        (MODERN, {}),
        (MODERN, {f"{ENVELOPE}protocolVersion": MODERN}),
        (
            MODERN,
            {
                f"{ENVELOPE}protocolVersion": "1999-01-01",
                f"{ENVELOPE}clientInfo": {"name": TYPED, "version": "1"},
                f"{ENVELOPE}clientCapabilities": {},
            },
        ),
    ],
    ids=["other_protocol", "no_envelope", "cut_envelope", "unknown_version"],
)
def test_a_call_with_a_wrong_envelope_has_no_line_and_no_answer(tmp_path, version, meta) -> None:
    """The known limit: the SDK turns these down before its middleware, so no tool runs either."""
    with serve(tmp_path, version) as session:
        session.call(**ask())
        answer = session.receive(session.send("tools/call", ask() | {"_meta": meta}))
    assert "error" in answer and "result" not in answer
    assert [line["outcome"] for line in entries(tmp_path)] == ["answered"]
    assert TYPED not in (tmp_path / "stderr.txt").read_text()


def test_a_cancelled_call_is_logged_as_failed(tmp_path) -> None:
    with serve(tmp_path) as session:
        slow = session.send("tools/call", fail("slow"))
        session.send("notifications/cancelled", {"requestId": slow}, notification=True)
        # The cancelled call gets no answer, so the next message is the answer to this one.
        session.call(**ask())
    assert sorted((line["tool"], line["outcome"]) for line in entries(tmp_path)) == [
        ("fail", "failed"),
        (NAME, "answered"),
    ]


def test_an_answer_that_cannot_be_logged_is_withheld(tmp_path) -> None:
    with serve(tmp_path, **{FILE_SIZE_VARIABLE: "100"}) as session:
        # The first line is cut at 100 bytes, and nothing more fits after it.
        answers = [session.call(**ask()), session.call(**ask()), session.call(**ask(metric=TYPED))]
    message = "The audit log cannot be written, so this call gets no answer."
    assert [answer.get("result") for answer in answers] == [None] * 3
    assert [answer["error"]["message"] for answer in answers] == [message] * 3
    assert "audit log" not in (tmp_path / "stderr.txt").read_text()
    assert "ERROR governed_metrics_mcp" in (tmp_path / "stderr.txt").read_text()


def test_a_cut_line_does_not_spoil_the_next_one(tmp_path, monkeypatch) -> None:
    path = tmp_path / "audit.jsonl"
    log, write = AuditLog(path), os.write
    monkeypatch.setattr(os, "write", lambda fd, body: write(fd, body[:5]))
    with pytest.raises(AuditError):
        log.write({"n": "first"})
    monkeypatch.undo()
    # Another server, or this one after a restart.
    AuditLog(path).write({"n": "second"})
    log.write({"n": "third"})
    assert path.read_text() == '{"n":\n{"n":"second"}\n{"n":"third"}\n'


def test_a_pipe_is_refused_without_waiting_for_a_reader(tmp_path) -> None:
    os.mkfifo(tmp_path / "pipe")
    with pytest.raises(AuditError, match="not a regular file"):
        AuditLog(tmp_path / "pipe")


def test_two_servers_can_share_the_file(tmp_path) -> None:
    with serve(tmp_path) as one, serve(tmp_path) as other:
        for _ in range(20):
            sent = [(session, session.send("tools/call", ask())) for session in (one, other)]
            for session, request_id in sent:
                session.receive(request_id)
    assert [line["outcome"] for line in entries(tmp_path)] == ["answered"] * 40


def write_lines(path: pathlib.Path, writer: int, count: int, start) -> None:
    log = AuditLog(path)
    start.wait(60)
    for number in range(count):
        log.write({"writer": writer, "number": number, "padding": "x" * 230})


def test_writers_at_the_same_time_leave_only_whole_lines(tmp_path) -> None:
    """GMM-28: a check while another append crossed a page saw no newline and added one."""
    writers, count = 4, 5_000
    spawn = multiprocessing.get_context("spawn")
    start = spawn.Barrier(writers)
    path = tmp_path / "audit.jsonl"
    processes = [
        spawn.Process(target=write_lines, args=(path, writer, count, start))
        for writer in range(writers)
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join(60)
        process.kill()
    assert [process.exitcode for process in processes] == [0] * writers

    lines = path.read_text().splitlines()
    assert lines.count("") == 0
    written = [(entry["writer"], entry["number"]) for entry in map(json.loads, lines)]
    assert sorted(written) == [(w, n) for w in range(writers) for n in range(count)]


def test_a_failed_write_releases_the_lock(tmp_path, monkeypatch) -> None:
    def full_disk(fd: int, body: bytes) -> int:
        raise OSError(errno.ENOSPC, "No space left on device")

    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    monkeypatch.setattr(os, "write", full_disk)
    with pytest.raises(AuditError, match="No space left"):
        log.write({"n": "failed"})
    monkeypatch.undo()
    AuditLog(path).write({"n": "next"})
    assert path.read_text() == '{"n":"next"}\n'


def test_a_lock_that_is_never_released_fails_the_write_instead_of_hanging(tmp_path) -> None:
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    with path.open() as other:
        fcntl.flock(other, fcntl.LOCK_EX)
        started = time.monotonic()
        with pytest.raises(AuditError, match="another server"):
            log.write({"n": "blocked"})
        assert 0.9 < time.monotonic() - started < 10
        assert path.read_text() == ""
    log.write({"n": "free"})
    assert path.read_text() == '{"n":"free"}\n'


def test_the_file_is_private_and_its_folder_is_created(tmp_path) -> None:
    path = tmp_path / "new" / "folder" / "audit.jsonl"
    AuditLog(path).write({"n": 1})
    path.chmod(0o644)
    AuditLog(path).write({"n": 2})
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert path.read_text() == '{"n":1}\n{"n":2}\n'


def test_every_refusal_rule_in_the_source_is_in_the_audit_list() -> None:
    """A rule missing from RULES is logged as `other`. Rules held in a variable are `Limit`s."""
    root = pathlib.Path(governed_metrics_mcp.__file__).parent
    calls = [
        node.args[0]
        for path in root.rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "Refusal"
    ]
    written = {rule.value for rule in calls if isinstance(rule, ast.Constant)}
    assert {"date-order", "gold-only", "filter-value"} <= written <= RULES
    assert {"time-range-limit", "row-limit", "timeout", "scan-limit"} <= RULES


def test_dimensions_are_logged_once_in_allowlist_order(tmp_path) -> None:
    sent = [d.value for d in reversed(Dimension)] * 200
    with serve(tmp_path) as session:
        session.call(**ask(dimensions=sent))
    [line] = entries(tmp_path)
    assert line["dimensions"] == [d.value for d in Dimension]
    assert line["unlisted"] == []
