"""What a run cost, from the token counts the API returned."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from types import MappingProxyType

from pydantic import BaseModel, ConfigDict, NonNegativeInt


class Usage(BaseModel):
    """The API's own names. `input_tokens` leaves out the cached ones."""

    model_config = ConfigDict(extra="forbid")
    input_tokens: NonNegativeInt
    output_tokens: NonNegativeInt
    cache_read_input_tokens: NonNegativeInt
    cache_creation_input_tokens: NonNegativeInt


@dataclass(frozen=True)
class Price:
    """USD per million tokens. A cache write is one that lives 5 minutes."""

    input: Decimal
    output: Decimal
    cache_read: Decimal
    cache_write: Decimal


PRICES_SOURCE = "https://platform.claude.com/docs/en/about-claude/pricing"
PRICES_READ_ON = "2026-12-25"
PRICES: Mapping[str, Price] = MappingProxyType(
    {"claude-sonnet-5-6": Price(Decimal(2), Decimal(10), Decimal("0.10"), Decimal("2.50"))}
)


def total(usages: Iterable[Usage]) -> Usage:
    usages = list(usages)
    return Usage(**{name: sum(getattr(u, name) for u in usages) for name in Usage.model_fields})


def cost_usd(model: str, usage: Usage) -> Decimal:
    """Raises `KeyError` for a model with no price: an unknown cost must not read as zero."""
    price = PRICES[model]
    return (
        usage.input_tokens * price.input
        + usage.output_tokens * price.output
        + usage.cache_read_input_tokens * price.cache_read
        + usage.cache_creation_input_tokens * price.cache_write
    ) / 1_000_000
