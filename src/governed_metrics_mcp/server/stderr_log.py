"""Log records on stderr without their text: MCP clients keep a server's stderr (rule 6).

Exception texts and log messages of the SDK, MetricFlow, DuckDB and Trino repeat dates, SQL and
values. So a record shows its level, logger, exception types and places in the code, for every
library.
"""

from __future__ import annotations

import contextlib
import logging
import pathlib
import sys
import traceback
import warnings


def _place(filename: str, line: int) -> str:
    return f"{pathlib.PurePath(filename).name}:{line}"


def _exceptions(raised: BaseException | None) -> list[str]:
    """A line for the exception, for a group's parts, and for the causes."""
    lines: list[str] = []
    seen: set[int] = set()
    left = [raised]
    while left:
        exc = left.pop()
        if exc is None or id(exc) in seen:
            continue
        seen.add(id(exc))
        places = [
            f"{_place(frame.f_code.co_filename, line)} in {frame.f_code.co_name}"
            for frame, line in traceback.walk_tb(exc.__traceback__)
        ]
        lines.append(f"  {type(exc).__name__}: {' > '.join(places)}")
        left.append(exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__))
        if isinstance(exc, BaseExceptionGroup):
            left.extend(reversed(exc.exceptions))
    return lines


class PlacesOnlyFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        place = f"{_place(record.pathname, record.lineno)} in {record.funcName}"
        first = f"{record.levelname} {record.name} {place} (text left out)"
        return "\n".join([first, *_exceptions(record.exc_info[1] if record.exc_info else None)])


def _show_warning(
    message: object, category: type[Warning], filename: str, lineno: int, *_: object, **__: object
) -> None:
    line = f"WARNING {category.__name__} {_place(filename, lineno)} (text left out)"
    # Like Python's own: a closed stderr must not fail the call that warned.
    with contextlib.suppress(OSError):
        print(line, file=sys.stderr)


def install() -> None:
    """Take over the root logger, before the SDK sets up its own, and Python's warnings."""
    handler = logging.StreamHandler()
    handler.setFormatter(PlacesOnlyFormatter())
    # At INFO, MetricFlow logs every step of every query.
    logging.basicConfig(level=logging.WARNING, handlers=[handler])
    warnings.showwarning = _show_warning
