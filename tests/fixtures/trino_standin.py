"""A local HTTP server that speaks enough of Trino's statement protocol for the real client.

It answers each query with a list of `Poll`s, one per request, and repeats the last one that is
not final. It records the requests, so a test can tell that a query was cancelled.
"""

from __future__ import annotations

import http.server
import json
import pathlib
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field

import certifi
import trino

PASSWORD = "planted-password-7316"  # noqa: S105 (never a real one)


def write_credentials(directory: pathlib.Path) -> pathlib.Path:
    """The two files `connect_readonly` reads, with a planted password."""
    directory.mkdir(exist_ok=True)
    (directory / "password").write_text(f"{PASSWORD}\n")
    # Any valid certificate bundle: no test connects with it.
    (directory / "trino-cert.pem").write_bytes(pathlib.Path(certifi.where()).read_bytes())
    return directory


@dataclass(frozen=True)
class Poll:
    scanned: int = 0
    rows: Sequence[Sequence[object]] = ()
    final: bool = False
    error: str | None = None
    seconds: float = 0


@dataclass
class StandIn:
    polls: Sequence[Poll]
    requests: list[str] = field(default_factory=list)
    port: int = 0
    cancel_status: int = 204

    def connect(self) -> trino.dbapi.Connection:
        return trino.dbapi.connect(
            host="127.0.0.1", port=self.port, user="test", http_scheme="http", max_attempts=1
        )

    def body(self, step: int) -> dict:
        poll = self.polls[min(step, len(self.polls) - 1)]
        time.sleep(poll.seconds)
        body = {
            "id": "query_1",
            "infoUri": "http://127.0.0.1/info",
            "stats": {"state": "RUNNING", "physicalInputBytes": poll.scanned},
        }
        if poll.rows:
            kind = {"rawType": "double", "arguments": []}
            body["columns"] = [{"name": "value", "type": "double", "typeSignature": kind}]
            body["data"] = [list(row) for row in poll.rows]
        if poll.error:
            body["error"] = {
                "errorName": poll.error,
                "errorType": "INTERNAL_ERROR",
                "message": f"{poll.error} on a table of the warehouse",
            }
        if not poll.final and not poll.error:
            body["nextUri"] = f"http://127.0.0.1:{self.port}/v1/statement/query_1/{step + 1}"
        return body


@contextmanager
def trino_standin(*polls: Poll) -> Iterator[StandIn]:
    standin = StandIn(polls)

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            return None

        def answer(self, step: int) -> None:
            body = json.dumps(standin.body(step)).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:
            standin.requests.append("POST")
            self.rfile.read(int(self.headers["Content-Length"]))
            self.answer(0)

        def do_GET(self) -> None:
            standin.requests.append("GET")
            self.answer(int(self.path.rsplit("/", 1)[-1]))

        def do_DELETE(self) -> None:
            standin.requests.append("DELETE")
            self.send_response(standin.cancel_status)
            self.send_header("Content-Length", "0")
            self.end_headers()

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    standin.port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield standin
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
