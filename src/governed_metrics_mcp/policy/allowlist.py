"""The metrics, dimensions and grains the server may serve.

Anything ODP publishes that is not named here stays hidden, and a name here that ODP does not
publish stops the server at startup. As tool argument types, the enums become the schema's enums.
GMM-13 chooses the v0.1 metrics; these two prove the mechanism.
"""

from __future__ import annotations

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
