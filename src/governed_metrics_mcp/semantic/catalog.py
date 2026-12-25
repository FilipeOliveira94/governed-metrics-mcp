"""The allowlisted metrics of one published manifest, loaded once at startup."""

from __future__ import annotations

import logging
import pathlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from governed_metrics_mcp.policy.allowlist import (
    NAMES_OF_ONE_THING,
    PERSONAL_COLUMN,
    Dimension,
    Grain,
    Metric,
)
from governed_metrics_mcp.semantic.engine import MetricCompiler
from governed_metrics_mcp.semantic.lineage import LineageIndex
from governed_metrics_mcp.semantic.manifest import ManifestError
from governed_metrics_mcp.semantic.published import (
    MANIFEST_FILE,
    SEMANTIC_MANIFEST_FILE,
    Build,
    read_published,
    read_run,
)

# ODP's own record of which export days landed, read for the as-of time (rule 5). No client can
# ask for it.
EXPORT_DAYS_METRIC = "bioguardia_export_days_landed"
EXPORT_SOURCE_DIMENSION = "export_day__source_id"


@dataclass(frozen=True)
class MetricInfo:
    name: Metric
    description: str | None
    type: str
    dimensions: tuple[Dimension, ...]
    grains: tuple[Grain, ...]
    grain_note: str | None


@dataclass(frozen=True)
class Catalog:
    """What the server may serve: every name in it is allowlisted and in the manifest.

    `unchecked_names` are the dimensions this build can have repeated names in: the policy refuses
    them, and serves everything else.
    """

    build: Build
    metrics: Mapping[Metric, MetricInfo]
    compiler: MetricCompiler
    lineage: LineageIndex
    unchecked_names: frozenset[Dimension]


def _table(owner: Any) -> str:
    """The table of a semantic model or a time spine."""
    relation = owner.node_relation
    return f"{relation.database}.{relation.schema_name}.{relation.alias}"


def _tables(compiler: MetricCompiler) -> set[str]:
    """Every table the semantic manifest names, time spines included."""
    manifest = compiler.manifest
    return set(
        map(_table, (*manifest.semantic_models, *manifest.project_configuration.time_spines))
    )


def _group_by_names(model: Any, dimension: Any) -> set[str]:
    """The names a request can use for a dimension of a semantic model."""
    prefixes = {entity.name for entity in model.entities} | {model.primary_entity}
    return {f"{prefix}__{dimension.name}" for prefix in prefixes}


def _check_columns(compiler: MetricCompiler) -> None:
    """Refuse a person, a location or free text, and an allowlisted name on another column.

    It reads every semantic model, not only the served metrics' ones: a match means that ODP's own
    Gold boundary failed. The expression is not named, because it can hold any relation (rule 2).
    """
    for model in compiler.manifest.semantic_models:
        for item in (*model.dimensions, *model.entities):
            words = [item.name, *re.findall(r"\w+", item.expr or "")]
            if any(PERSONAL_COLUMN.fullmatch(word) for word in words):
                raise ManifestError(
                    f"{item.name} in semantic model {model.name} looks like"
                    " a person, a location or free text"
                )
        for dimension in model.dimensions:
            names = _group_by_names(model, dimension)
            if dimension.expr not in (None, dimension.name) and names.intersection(Dimension):
                [name] = names.intersection(Dimension)
                raise ManifestError(f"{name} is not the column {dimension.name} in the manifest")


def _check_export_days(compiler: MetricCompiler) -> None:
    """Without the export days no answer has an as-of time, so the server does not start."""
    if EXPORT_DAYS_METRIC not in {metric.name for metric in compiler.manifest.metrics}:
        raise ManifestError(f"{EXPORT_DAYS_METRIC} is not in the manifest")
    if EXPORT_SOURCE_DIMENSION not in compiler.dimensions(EXPORT_DAYS_METRIC):
        raise ManifestError(f"{EXPORT_DAYS_METRIC} has no {EXPORT_SOURCE_DIMENSION}")
    if compiler.grains(EXPORT_DAYS_METRIC)[0] != Grain.DAY:
        raise ManifestError(f"{EXPORT_DAYS_METRIC} is not a metric per day")


def _check_build_order(compiler: MetricCompiler, lineage: LineageIndex) -> None:
    """ODP must write the export days after every table a metric or dimension reads (ODP-201).

    Otherwise a Gold build that is running, or that failed halfway, names a day that the values do
    not have, and the answer's as-of day is wrong.
    """
    manifest = compiler.manifest
    [metric] = [metric for metric in manifest.metrics if metric.name == EXPORT_DAYS_METRIC]
    [landed] = metric.type_params.input_measures
    measures = {
        _table(model): {m.name for m in model.measures} for model in manifest.semantic_models
    }
    days = [table for table, names in measures.items() if landed.name in names]
    before = {model.table for model in lineage.behind(days).models}
    if late := sorted(set(measures) - before):
        raise ManifestError(
            f"{MANIFEST_FILE}: this Gold build can name a day as loaded before it is in"
            f" {', '.join(late)}"
        )


def _unchecked_names(compiler: MetricCompiler, lineage: LineageIndex) -> frozenset[Dimension]:
    """The names of one thing that ODP's build does not check for repeats.

    `_check_columns` ran before, so such a dimension is the column of its own name.
    """
    return frozenset(
        name
        for name in NAMES_OF_ONE_THING
        for model in compiler.manifest.semantic_models
        for dimension in model.dimensions
        if name in _group_by_names(model, dimension)
        and not lineage.is_checked_unique(_table(model), dimension.name)
    )


def _describe(compiler: MetricCompiler) -> dict[Metric, MetricInfo]:
    published = {metric.name: metric for metric in compiler.manifest.metrics}
    if missing := sorted(set(Metric) - set(published)):
        raise ManifestError(f"allowlisted metrics not in the manifest: {', '.join(missing)}")
    infos = {}
    for name in Metric:
        metric = published[name]
        dimensions, grains = compiler.dimensions(name), compiler.grains(name)
        note = metric.config.meta.get("grain") if metric.config else None
        infos[name] = MetricInfo(
            name=name,
            description=metric.description,
            type=metric.type.value,
            dimensions=tuple(d for d in Dimension if d in dimensions),
            grains=(*(g for g in Grain if g in grains), Grain.WHOLE_RANGE),
            grain_note=note if isinstance(note, str) else None,
        )
    served = {d for info in infos.values() for d in info.dimensions}
    if missing := sorted(set(Dimension) - served):
        raise ManifestError(f"allowlisted dimensions not in the manifest: {', '.join(missing)}")
    return infos


def load_catalog(directory: pathlib.Path) -> Catalog:
    """Load a local copy of ODP's published files, or raise `ManifestError` with the reason."""
    # On a bad manifest MetricFlow warns once per metric, which would bury the reason raised here.
    for name in ("metricflow_semantics", "metricflow_semantic_interfaces"):
        logging.getLogger(name).setLevel(logging.ERROR)
    run = read_run(directory)
    body = read_published(directory, run, SEMANTIC_MANIFEST_FILE)
    try:
        compiler = MetricCompiler(body.decode())
        _check_columns(compiler)
        metrics = _describe(compiler)
        _check_export_days(compiler)
    except ManifestError:
        raise
    # Parsing raises pydantic errors and MetricFlow raises several of its own, with no shared base.
    except Exception as exc:
        reason = (str(exc).splitlines() or [""])[0]
        raise ManifestError(
            f"{SEMANTIC_MANIFEST_FILE} is not a valid semantic manifest: "
            f"{type(exc).__name__}: {reason}"
        ) from exc
    lineage = LineageIndex(read_published(directory, run, MANIFEST_FILE), _tables(compiler))
    _check_build_order(compiler, lineage)
    unchecked = _unchecked_names(compiler, lineage)
    return Catalog(run.build, MappingProxyType(metrics), compiler, lineage, unchecked)
