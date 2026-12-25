"""The metrics, dimensions and grains the server may serve.

Anything ODP publishes that is not named here stays hidden, and a name here that ODP does not
publish stops the server at startup. As tool argument types, the enums become the schema's enums.
A new metric also needs its entry in `ARRIVAL`, and reference SQL in `tests/fixtures/reference.py`;
a new dimension needs one in `FILTER_VALUES`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from enum import StrEnum


class Metric(StrEnum):
    # Operations
    PATROL_MINUTES = "bioguardia_patrol_minutes"
    PATROLLED_ZONE_HOURS = "bioguardia_patrolled_zone_hours"
    DEFORESTATION_ALERTS = "bioguardia_deforestation_alerts"
    CONFIRMED_ALERTS = "bioguardia_confirmed_deforestation_alerts"
    DAYS_TO_VALIDATION = "bioguardia_mean_days_to_validation"
    INCIDENTS = "bioguardia_incidents"
    RESOLVED_INCIDENTS = "bioguardia_resolved_incidents"
    HOURS_TO_RESOLUTION = "bioguardia_mean_hours_to_resolution"
    INFRACTION_NOTICES = "bioguardia_infraction_notices"
    FINES_BRL = "bioguardia_fines_brl"
    # Restoration
    SURVIVAL_30D = "bioguardia_seedling_survival_30d"
    SURVIVAL_90D = "bioguardia_seedling_survival_90d"
    SURVIVAL_365D = "bioguardia_seedling_survival_365d"
    AGB_CARBON = "bioguardia_agb_carbon_stock_mg"
    TOTAL_CARBON = "bioguardia_total_carbon_stock_mg"
    # Biodiversity
    NAIVE_OCCUPANCY = "bioguardia_naive_occupancy"
    SPECIES_RICHNESS = "bioguardia_species_richness"
    ACOUSTIC_DETECTIONS = "bioguardia_acoustic_detections"
    CAMERA_TRAP_DETECTIONS = "bioguardia_camera_trap_detections"
    CAMERA_IMAGES = "bioguardia_camera_images"
    BLANK_IMAGE_RATE = "bioguardia_blank_image_rate"


class Dimension(StrEnum):
    """Group-by names. Never a person, a person's location or free text (rule 3)."""

    ZONE_CODE = "zone__zone_code"
    ZONE_TYPE = "zone__zone_type"
    RESERVE_NAME = "zone__reserve_name"
    UF = "zone__uf"
    SPECIES_NAME = "species__scientific_name"
    TAXON_GROUP = "species__taxon_group"
    ALERT_SENSOR = "alert__sensor"
    INCIDENT_SEVERITY = "incident__severity"
    INCIDENT_TYPE = "incident__incident_type"
    INFRACTION_TYPE = "enforcement_outcome__infraction_type"
    DETECTION_METHOD = "species_activity__method"


class Grain(StrEnum):
    """`whole_range` is one value for all the days asked for; any other is one value per period."""

    HOUR = "hour"
    DAY = "day"
    WEEK = "week"
    MONTH = "month"
    QUARTER = "quarter"
    YEAR = "year"
    WHOLE_RANGE = "whole_range"


class Arrival(StrEnum):
    """Which exports bring a metric's rows: they decide the as-of day (`policy/freshness.py`)."""

    WITH_ITS_DAY = "with_its_day"
    # The export of the day a patrol ended: its hours before midnight come with the next day's.
    NEXT_DAY = "next_day"
    # Later exports too: an alert is validated, an incident is resolved, a lot is checked again.
    CHANGES_LATER = "changes_later"
    # As above, and the month's drone surveys come with the first export of the next month.
    NEXT_MONTH = "next_month"


ARRIVAL: Mapping[Metric, Arrival] = {
    Metric.PATROL_MINUTES: Arrival.NEXT_DAY,
    Metric.PATROLLED_ZONE_HOURS: Arrival.NEXT_DAY,
    Metric.DEFORESTATION_ALERTS: Arrival.CHANGES_LATER,
    Metric.CONFIRMED_ALERTS: Arrival.CHANGES_LATER,
    Metric.DAYS_TO_VALIDATION: Arrival.CHANGES_LATER,
    Metric.INCIDENTS: Arrival.CHANGES_LATER,
    Metric.RESOLVED_INCIDENTS: Arrival.CHANGES_LATER,
    Metric.HOURS_TO_RESOLUTION: Arrival.CHANGES_LATER,
    Metric.INFRACTION_NOTICES: Arrival.CHANGES_LATER,
    Metric.FINES_BRL: Arrival.CHANGES_LATER,
    Metric.SURVIVAL_30D: Arrival.CHANGES_LATER,
    Metric.SURVIVAL_90D: Arrival.CHANGES_LATER,
    Metric.SURVIVAL_365D: Arrival.CHANGES_LATER,
    Metric.AGB_CARBON: Arrival.NEXT_MONTH,
    Metric.TOTAL_CARBON: Arrival.NEXT_MONTH,
    Metric.NAIVE_OCCUPANCY: Arrival.WITH_ITS_DAY,
    Metric.SPECIES_RICHNESS: Arrival.WITH_ITS_DAY,
    Metric.ACOUSTIC_DETECTIONS: Arrival.WITH_ITS_DAY,
    Metric.CAMERA_TRAP_DETECTIONS: Arrival.WITH_ITS_DAY,
    Metric.CAMERA_IMAGES: Arrival.WITH_ITS_DAY,
    Metric.BLANK_IMAGE_RATE: Arrival.WITH_ITS_DAY,
}

# Text a filter value may hold: letters with accents, digits, spaces and . ' ( ) _ -
# Never { } % or #: MetricFlow renders filters as Jinja templates, quoted values included.
VALUE_PATTERN = r"^[0-9A-Za-zÀ-ÖØ-öø-ÿ .'()_-]{1,80}$"

_INCIDENT_TYPES = (
    "illegal_logging",
    "poaching",
    "encroachment",
    "illegal_mining",
    "trash_dumping",
    "invasive_species",
    "road_kill",
    "trap_found",
    "unauthorized_fire",
    "wildfire",
    "unknown",  # Gold writes this for a type the export left out.
)
# fmt: off
_STATES = (
    "AC", "AL", "AM", "AP", "BA", "CE", "DF", "ES", "GO", "MA", "MG", "MS", "MT", "PA",
    "PB", "PE", "PI", "PR", "RJ", "RN", "RO", "RR", "RS", "SC", "SE", "SP", "TO",
)
# fmt: on

# The values each field can be filtered by; None means any text that fits VALUE_PATTERN.
# The lists are the closed sets of ODP's contracts (config/contracts/bioguardia_ops/).
FILTER_VALUES: Mapping[Dimension, tuple[str, ...] | None] = {
    Dimension.ZONE_CODE: None,
    Dimension.ZONE_TYPE: ("core", "buffer", "restoration", "riparian", "sustainable_use"),
    Dimension.RESERVE_NAME: None,
    Dimension.UF: _STATES,
    Dimension.SPECIES_NAME: None,
    Dimension.TAXON_GROUP: ("bird", "mammal", "amphibian", "reptile", "insect", "tree", "plant"),
    Dimension.ALERT_SENSOR: ("optical", "radar"),
    Dimension.INCIDENT_SEVERITY: ("1", "2", "3", "4", "5"),
    Dimension.INCIDENT_TYPE: _INCIDENT_TYPES,
    Dimension.INFRACTION_TYPE: _INCIDENT_TYPES,
    Dimension.DETECTION_METHOD: ("acoustic", "camera_trap"),
}

# Names that a reader takes for one thing, here one zone. They are refused when ODP's build does not
# check that they are unique: two zones under one code give a wrong number that looks right. The
# other zone fields are attributes that zones share.
NAMES_OF_ONE_THING = frozenset({Dimension.ZONE_CODE})

# Fields that are whole numbers in Gold. They are text to the client, in a filter and in an
# answer, so a value it reads can be sent back.
WHOLE_NUMBERS = frozenset({Dimension.INCIDENT_SEVERITY})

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
