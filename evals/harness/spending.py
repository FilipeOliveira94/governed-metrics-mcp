"""The spending limit: `evals/runs/spending.jsonl`, one line before and one after each request.

A line before the request reserves the most it can cost; the one after it says what it did cost.
A reservation with no second line counts in full, so a crash or a timeout cannot hide a cost. The
limit holds for all runs of one kind together, failed ones included.
"""

from __future__ import annotations

import fcntl
import json
import pathlib
from decimal import Decimal
from types import TracebackType
from typing import Self

from harness.record import RunError, append_line

SPENDING_FILE = "spending.jsonl"


class SpendingLimit(Exception):
    """The next request could cost more than what is left. It was not sent."""


class Spending:
    """Open it with `with`: a second run at the same time would not see what this one spends."""

    def __init__(self, path: pathlib.Path, kind: str, run: str, limit: Decimal) -> None:
        self._path, self._kind, self._run, self._limit = path, kind, run, limit
        self._entries: dict[int, tuple[str, Decimal]] = {}

    def __enter__(self) -> Self:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._file = self._path.open("a+", encoding="utf-8")
        try:
            fcntl.flock(self._file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self._file.close()
            raise RunError("another run is using the spending record") from None
        try:
            self._load()
        except BaseException:
            self._file.close()
            raise
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._file.close()

    def _load(self) -> None:
        self._file.seek(0)
        try:
            for line in self._file:
                entry = json.loads(line)
                number, usd = entry["request"], Decimal(entry["usd"])
                if entry["event"] == "reserved":
                    self._entries[number] = (entry["kind"], usd)
                else:
                    self._entries[number] = (self._entries[number][0], usd)
        except (ValueError, KeyError, TypeError, ArithmeticError):
            # Reading on would forget a cost.
            raise RunError(f"{self._path} cannot be read, so the spending is not known") from None

    @property
    def spent(self) -> Decimal:
        return sum((usd for kind, usd in self._entries.values() if kind == self._kind), Decimal(0))

    def reserve(self, usd: Decimal) -> int:
        """The number to settle the request with. Raises `SpendingLimit` instead of passing it."""
        if self.spent + usd > self._limit:
            raise SpendingLimit
        number = max(self._entries, default=0) + 1
        self._write(number, "reserved", usd)
        self._entries[number] = (self._kind, usd)
        return number

    def settle(self, number: int, usd: Decimal) -> None:
        self._write(number, "settled", usd)
        self._entries[number] = (self._kind, usd)

    def _write(self, number: int, event: str, usd: Decimal) -> None:
        entry = {"request": number, "event": event, "usd": str(usd)}
        if event == "reserved":
            entry |= {"kind": self._kind, "run": self._run}
        append_line(self._file, json.dumps(entry))
