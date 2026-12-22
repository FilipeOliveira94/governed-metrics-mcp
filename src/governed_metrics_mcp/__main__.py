"""Starts the server on stdio: `python -m governed_metrics_mcp`."""

from __future__ import annotations

import os
import pathlib
import sys

from governed_metrics_mcp.policy.audit import AuditError, AuditLog
from governed_metrics_mcp.semantic.catalog import Catalog, load_catalog
from governed_metrics_mcp.semantic.engine import Dialect
from governed_metrics_mcp.semantic.manifest import ManifestError
from governed_metrics_mcp.server.app import create_server
from governed_metrics_mcp.server.context import ServerContext
from governed_metrics_mcp.server.tools import TOOLS

MANIFEST_DIR_VARIABLE = "GOVERNED_METRICS_MANIFEST_DIR"
AUDIT_LOG_VARIABLE = "GOVERNED_METRICS_AUDIT_LOG"


def _load() -> Catalog:
    directory = os.environ.get(MANIFEST_DIR_VARIABLE)
    if not directory:
        raise ManifestError(f"set {MANIFEST_DIR_VARIABLE} to the folder with the published files")
    return load_catalog(pathlib.Path(directory).expanduser())


def _open_audit_log() -> AuditLog:
    path = os.environ.get(AUDIT_LOG_VARIABLE)
    if not path:
        raise AuditError(f"set {AUDIT_LOG_VARIABLE} to the absolute path of the audit log file")
    return AuditLog(pathlib.Path(path).expanduser())


def main() -> int:
    try:
        catalog = _load()
        audit_log = _open_audit_log()
    except (ManifestError, AuditError) as exc:
        print(f"governed-metrics-mcp: not starting: {exc}", file=sys.stderr)
        return 2
    create_server(ServerContext(catalog, Dialect.TRINO), TOOLS, audit_log).run("stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
