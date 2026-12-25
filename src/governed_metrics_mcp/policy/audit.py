"""The audit log (rule 6): one JSON line per tool call, made only of names this server knows.

A client can type anything into a name, a person's or a password included. So a line holds the
server's own copy of a name it knows, and only says which fields had one it does not know.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import pathlib
import stat
import time
from collections.abc import Collection, Iterator, Mapping
from enum import StrEnum
from typing import Any

from governed_metrics_mcp.policy.allowlist import Dimension, Grain, Metric
from governed_metrics_mcp.policy.limits import Limit

UNKNOWN_TOOL = "unknown-tool"
INVALID_ARGUMENTS = "invalid-arguments"
INVALID_REQUEST = "invalid-request"
OTHER_RULE = "other"
# How long a write waits for the servers that share the file. An append takes microseconds.
LOCK_SECONDS = 1
# Every rule a `Refusal` in this package has. Any other is logged as `other`, so that a rule made
# from a value cannot reach the log.
RULES = frozenset(
    {
        "ambiguous-zone",
        "date-order",
        "date-range",
        "dimension",
        "filter-count",
        "filter-field",
        "filter-operator",
        "filter-value",
        "gold-only",
        "grain",
        "metric",
        "repeated-dimension",
        *(limit.value for limit in Limit),
    }
)


class Outcome(StrEnum):
    ANSWERED = "answered"
    REFUSED = "refused"
    FAILED = "failed"


class AuditError(Exception):
    """The audit log cannot be opened or written."""


class AuditLog:
    """Appends lines to a file that only its owner can read. Several servers can share the file."""

    def __init__(self, path: pathlib.Path) -> None:
        if not path.is_absolute():
            raise AuditError(f"the audit log needs an absolute path, not {path}")
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            self._fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600)
            if not stat.S_ISREG(os.fstat(self._fd).st_mode):
                raise AuditError(f"the audit log {path} is not a regular file")
            os.fchmod(self._fd, 0o600)
        except OSError as exc:
            raise AuditError(f"cannot open the audit log {path}: {exc.strerror}") from exc

    @contextlib.contextmanager
    def _locked(self) -> Iterator[None]:
        """Hold the file's lock. Bounded, because a suspended server could hold it forever."""
        give_up = time.monotonic() + LOCK_SECONDS
        while True:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > give_up:
                    raise AuditError("another server holds the audit log's lock") from None
                time.sleep(0.001)
        try:
            yield
        finally:
            fcntl.flock(self._fd, fcntl.LOCK_UN)

    def write(self, entry: Mapping[str, Any]) -> None:
        """Append one line in one write, or raise `AuditError`."""
        body = (json.dumps(entry, separators=(",", ":")) + "\n").encode()
        try:
            # Without the lock, the last byte can be from the middle of another server's append.
            with self._locked():
                # A full disk can cut a line, also one of an earlier or another server. The next
                # entry must not be glued to its remains.
                size = os.fstat(self._fd).st_size
                if size and os.pread(self._fd, 1, size - 1) != b"\n":
                    body = b"\n" + body
                written = os.write(self._fd, body)
        except OSError as exc:
            raise AuditError(f"cannot write the audit log: {exc.strerror}") from exc
        if written != len(body):
            raise AuditError("cannot write the audit log: the line was cut")


def known_names(params: object, tools: Collection[str]) -> dict[str, Any]:
    """The names in the raw params of a tool call, as the client sent them, before any check."""
    params = params if isinstance(params, Mapping) else {}
    arguments = params.get("arguments")
    arguments = arguments if isinstance(arguments, Mapping) else {}
    unlisted = []

    def known(field: str, sent: object, names: Collection[str]) -> str | None:
        if sent is None:
            return None
        for name in names:
            if name == sent:
                return str(name)
        unlisted.append(field)
        return None

    tool = known("tool", params.get("name"), tools)
    metric = known("metric", arguments.get("metric"), Metric)
    sent = arguments.get("dimensions")
    items = sent if isinstance(sent, list) else []
    dimensions = [str(name) for name in Dimension if name in items]
    if (sent is not None and not isinstance(sent, list)) or any(
        item not in dimensions for item in items
    ):
        unlisted.append("dimensions")
    grain = known("grain", arguments.get("grain"), Grain)
    return {
        "tool": tool,
        "metric": metric,
        "dimensions": dimensions,
        "grain": grain,
        "unlisted": unlisted,
    }
