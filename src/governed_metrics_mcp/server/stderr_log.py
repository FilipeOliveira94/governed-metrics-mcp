"""Log records on stderr without their text: MCP clients keep a server's stderr (rule 6).

Exception texts and log messages of the SDK, MetricFlow, DuckDB and Trino repeat dates, SQL and
values. So a record shows its level, logger, exception types and places in the code, for every
library.
"""

from __future__ import annotations

import logging
import pathlib
import traceback


def _place(filename: str, line: int, function: str) -> str:
    return f"{pathlib.PurePath(filename).name}:{line} in {function}"


class PlacesOnlyFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        place = _place(record.pathname, record.lineno, record.funcName)
        lines = [f"{record.levelname} {record.name} {place} (text left out)"]
        exc = record.exc_info[1] if record.exc_info else None
        seen: set[int] = set()
        while exc is not None and id(exc) not in seen:
            seen.add(id(exc))
            places = [
                _place(frame.f_code.co_filename, line, frame.f_code.co_name)
                for frame, line in traceback.walk_tb(exc.__traceback__)
            ]
            lines.append(f"  {type(exc).__name__}: {' > '.join(places)}")
            exc = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)
        return "\n".join(lines)


def install() -> None:
    """Take over the root logger, before the SDK sets up its own, and Python's warnings."""
    handler = logging.StreamHandler()
    handler.setFormatter(PlacesOnlyFormatter())
    # At INFO, MetricFlow logs every step of every query.
    logging.basicConfig(level=logging.WARNING, handlers=[handler])
    logging.captureWarnings(True)
