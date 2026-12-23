"""An audit log in a new temporary folder, for tests about something else."""

from __future__ import annotations

import pathlib
import tempfile

from governed_metrics_mcp.policy.audit import AuditLog


def scratch_log() -> AuditLog:
    return AuditLog(pathlib.Path(tempfile.mkdtemp(prefix="audit-")) / "audit.jsonl")
