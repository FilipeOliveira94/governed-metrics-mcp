"""The allowlisted metrics of one published manifest, loaded once at startup."""

from __future__ import annotations

import logging
import pathlib
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from governed_metrics_mcp.policy.allowlist import Dimension, Grain, Metric
from governed_metrics_mcp.semantic.engine import MetricCompiler
from governed_metrics_mcp.semantic.manifest import ManifestError
from governed_metrics_mcp.semantic.published import (
    SEMANTIC_MANIFEST_FILE,
    Build,
    read_published,
    read_run,
)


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
    """What the server may serve: every name in it is allowlisted and in the manifest."""

    build: Build
    metrics: Mapping[Metric, MetricInfo]
    compiler: MetricCompiler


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
            grains=tuple(g for g in Grain if g in grains),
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
        metrics = _describe(compiler)
    except ManifestError:
        raise
    # Parsing raises pydantic errors and MetricFlow raises several of its own, with no shared base.
    except Exception as exc:
        reason = (str(exc).splitlines() or [""])[0]
        raise ManifestError(
            f"{SEMANTIC_MANIFEST_FILE} is not a valid semantic manifest: "
            f"{type(exc).__name__}: {reason}"
        ) from exc
    return Catalog(run.build, MappingProxyType(metrics), compiler)
