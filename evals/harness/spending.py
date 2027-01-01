"""The spending limit: `evals/runs/spending.jsonl`, one line before and one after each request.

A line before the request reserves the most it can cost; the one after it says what it did cost.
A reservation with no second line counts in full, so a crash or a timeout cannot hide a cost. The
limit holds for all runs of one kind together, failed ones included.

When a model without a price answers, the second line says that the charge is unknown. The
reservation is then no upper bound, so nothing more is paid for until `run.py settle` adds a third.
"""

from __future__ import annotations

import fcntl
import json
import pathlib
from decimal import Decimal
from types import TracebackType
from typing import Self

from harness.record import RunError, Unpriced, append_line, redacted

SPENDING_FILE = "spending.jsonl"


class SpendingLimit(Exception):
    """The next request could cost more than what is left. It was not sent."""


class Spending:
    """Open it with `with`: a second run at the same time would not see what this one spends."""

    def __init__(self, path: pathlib.Path, kind: str, run: str, limit: Decimal) -> None:
        self._path, self._kind, self._run, self._limit = path, kind, run, limit
        self._entries: dict[int, tuple[str, Decimal]] = {}
        self._runs: dict[int, str] = {}
        # Each request that a model without a price answered, and what it was settled at.
        self._unknown: dict[int, Decimal | None] = {}
        # Reserved by this process, with no second line yet.
        self._open: dict[int, Decimal] = {}
        # The last answer without a price in this process, for the conversation's record.
        self.unpriced: Unpriced | None = None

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
                number = entry["request"]
                match entry["event"]:
                    case "reserved":
                        self._entries[number] = (entry["kind"], Decimal(entry["usd"]))
                        self._runs[number] = entry["run"]
                    case "settled":
                        self._book(number, Decimal(entry["usd"]))
                    case "unknown_charge" if number in self._entries:
                        self._unknown[number] = None
                    case _:
                        raise ValueError
        except (ValueError, KeyError, TypeError, ArithmeticError):
            # Reading on would forget a cost.
            raise RunError(f"{self._path} cannot be read, so the spending is not known") from None

    @property
    def spent(self) -> Decimal:
        return sum((usd for kind, usd in self._entries.values() if kind == self._kind), Decimal(0))

    @property
    def retained(self) -> Decimal:
        """Reserved by this process for requests whose billing nobody knows. Not the unknown
        charges, which are settled later."""
        return sum(self._open.values(), Decimal(0))

    @property
    def unknown_charge(self) -> str | None:
        """The request that blocks every paid call, as a sentence."""
        for number, usd in self._unknown.items():
            if usd is None:
                return f"request {number} of {self._runs[number]} has an unknown charge"
        return None

    def require_settled(self) -> None:
        if problem := self.unknown_charge:
            raise RunError(f"{problem}. Use `run.py settle` before another paid request")

    def settled_at(self, number: int) -> Decimal | None:
        """What an unknown charge of this run was settled at, or None if it was not yet."""
        if number not in self._unknown or self._runs[number] != self._run:
            raise RunError(f"request {number} is not an unknown charge of {self._run}")
        return self._unknown[number]

    def reserve(self, usd: Decimal) -> int:
        """The number to settle the request with. Raises `SpendingLimit` instead of passing it."""
        self.require_settled()
        if self.spent + usd > self._limit:
            raise SpendingLimit
        number = max(self._entries, default=0) + 1
        self._write(number, "reserved", usd)
        self._entries[number], self._runs[number] = (self._kind, usd), self._run
        self._open[number] = usd
        return number

    def settle(self, number: int, usd: Decimal) -> None:
        self._write(number, "settled", usd)
        self._book(number, usd)

    def _book(self, number: int, usd: Decimal) -> None:
        self._entries[number] = (self._entries[number][0], usd)
        self._open.pop(number, None)
        if number in self._unknown:
            self._unknown[number] = usd

    def mark_unpriced(self, number: int, model: str) -> Unpriced:
        """Blocks paid calls. The caller adds the tokens, if it can read them."""
        append_line(self._file, json.dumps({"request": number, "event": "unknown_charge"}))
        self._unknown[number] = None
        self._open.pop(number, None)
        reserved = self._entries[number][1]
        self.unpriced = Unpriced(request=number, model=redacted(str(model)), reserved_usd=reserved)
        return self.unpriced

    def _write(self, number: int, event: str, usd: Decimal) -> None:
        entry = {"request": number, "event": event, "usd": str(usd)}
        if event == "reserved":
            entry |= {"kind": self._kind, "run": self._run}
        append_line(self._file, json.dumps(entry))
