"""The metrics, dimensions and grains the server may serve.

Anything ODP publishes that is not named here stays hidden, and a name here that ODP does not
publish stops the server at startup. As tool argument types, the enums become the schema's enums.
GMM-13 chooses the v0.1 metrics; these two prove the mechanism. A new dimension also needs its
entry in `FILTER_VALUES`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from enum import StrEnum


class Metric(StrEnum):
    PATROL_MINUTES = "bioguardia_patrol_minutes"
    NAIVE_OCCUPANCY = "bioguardia_naive_occupancy"


class Dimension(StrEnum):
    """Group-by names. Never a person, a person's location or free text (rule 3)."""

    ZONE_CODE = "zone__zone_code"
    ZONE_TYPE = "zone__zone_type"
    RESERVE_NAME = "zone__reserve_name"
    SPECIES_NAME = "species__scientific_name"
    TAXON_GROUP = "species__taxon_group"


class Grain(StrEnum):
    HOUR = "hour"
    DAY = "day"
    WEEK = "week"
    MONTH = "month"
    QUARTER = "quarter"
    YEAR = "year"


# Text a filter value may hold: letters with accents, digits, spaces and . ' ( ) _ -
# Never { } % or #: MetricFlow renders filters as Jinja templates, quoted values included.
VALUE_PATTERN = r"^[0-9A-Za-zÀ-ÖØ-öø-ÿ .'()_-]{1,80}$"

# The values each field can be filtered by; None means any text that fits VALUE_PATTERN.
# The lists are the closed sets of ODP's contracts (config/contracts/bioguardia_ops/).
FILTER_VALUES: Mapping[Dimension, tuple[str, ...] | None] = {
    Dimension.ZONE_CODE: None,
    Dimension.ZONE_TYPE: ("core", "buffer", "restoration", "riparian", "sustainable_use"),
    Dimension.RESERVE_NAME: None,
    Dimension.SPECIES_NAME: None,
    Dimension.TAXON_GROUP: ("bird", "mammal", "amphibian", "reptile", "insect", "tree", "plant"),
}

# Column names that mean a person, a location or free text (rule 3). The first two lines and the
# id, document and coordinate patterns are ODP's Gold boundary (`bioguardia_gold_boundary` in its
# dbt_project.yml); the rest are names it does not cover.
PERSONAL_COLUMN = re.compile(
    r"birth_date|cpf|description|detections|email|full_name|home_municipality_code|is_human"
    r"|media_uri|municipality_code|notes|patrol_id|phone|seq"
    r"|(.*_)?(lat|lon|latitude|longitude|staff_id|citizen_id|document|cpf)"
    r"|(.*_)?(ranger|staff|citizen|leader|reporter|offender|payer|person|observer|pilot)"
    r"(_(id|name|code))?"
    r"|(.*_)?(email|phone|address|notes|comments?|remarks|geom|geometry|coordinates)"
    r"|(.*_)?(full_name|first_name|last_name|surname|gps(_.*)?)|((home|last|current)_)?location",
    re.IGNORECASE,
)
