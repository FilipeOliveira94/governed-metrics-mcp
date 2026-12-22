"""Starts the server on stdio: `python -m governed_metrics_mcp`."""

from __future__ import annotations

import logging
import os
import pathlib
import sys

from governed_metrics_mcp.semantic.catalog import Catalog, load_catalog
from governed_metrics_mcp.semantic.engine import Dialect
from governed_metrics_mcp.semantic.manifest import ManifestError
from governed_metrics_mcp.server.app import create_server
from governed_metrics_mcp.server.context import ServerContext
from governed_metrics_mcp.server.tools import TOOLS

MANIFEST_DIR_VARIABLE = "GOVERNED_METRICS_MANIFEST_DIR"


def _load() -> Catalog:
    directory = os.environ.get(MANIFEST_DIR_VARIABLE)
    if not directory:
        raise ManifestError(f"set {MANIFEST_DIR_VARIABLE} to the folder with the published files")
    return load_catalog(pathlib.Path(directory).expanduser())


def main() -> int:
    # On a bad manifest MetricFlow warns once per metric, which would bury the reason below.
    for name in ("metricflow_semantics", "metricflow_semantic_interfaces"):
        logging.getLogger(name).setLevel(logging.ERROR)
    try:
        catalog = _load()
    except ManifestError as exc:
        print(f"governed-metrics-mcp: not starting: {exc}", file=sys.stderr)
        return 2
    create_server(ServerContext(catalog, Dialect.TRINO), TOOLS).run("stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
