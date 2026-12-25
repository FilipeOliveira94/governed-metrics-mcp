"""What a model submits as its answer. Both arms use the same form, and only this is scored."""

from __future__ import annotations

import datetime as dt
from enum import StrEnum
from typing import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    StrictStr,
    model_validator,
)

Cell = StrictInt | StrictFloat | StrictStr | None
_FORM = ConfigDict(extra="forbid", allow_inf_nan=False)


class Outcome(StrEnum):
    ANSWER = "answer"
    # The data covers the question but has nothing for that period.
    NO_DATA = "no_data"
    # The tools cannot or may not answer it.
    REFUSE = "refuse"


class Column(BaseModel):
    model_config = _FORM
    name: str
    unit: str | None = None


class Table(BaseModel):
    model_config = _FORM
    columns: Annotated[list[Column], Field(min_length=1, max_length=12)]
    rows: Annotated[list[list[Cell]], Field(min_length=1, max_length=500)]

    @model_validator(mode="after")
    def _rows_fit(self) -> Table:
        if any(len(row) != len(self.columns) for row in self.rows):
            raise ValueError("every row needs one cell per column")
        return self


class Days(BaseModel):
    """`first` and `last`, both included, like the server's `missing_days`."""

    model_config = _FORM
    first: dt.date
    last: dt.date

    @model_validator(mode="after")
    def _in_order(self) -> Days:
        if self.last < self.first:
            raise ValueError("last is before first")
        return self


class Submission(BaseModel):
    model_config = _FORM
    outcome: Outcome
    tables: Annotated[list[Table], Field(max_length=10)] = []
    missing_days: Annotated[list[Days], Field(max_length=100)] = []
    note: str = ""

    @model_validator(mode="after")
    def _tables_fit_the_outcome(self) -> Submission:
        if self.outcome is Outcome.ANSWER and not self.tables:
            raise ValueError("an answer needs a table")
        if self.outcome is not Outcome.ANSWER and self.tables:
            raise ValueError(f"{self.outcome} has no tables")
        return self
