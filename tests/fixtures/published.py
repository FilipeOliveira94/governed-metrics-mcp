"""Writes a published build to a folder, laid out as ODP's `latest/`, from the fixture manifest."""

from __future__ import annotations

import hashlib
import json
import pathlib

from fixtures.proof import MANIFEST_PATH

BUILD_ID = "20261222T101500Z__manual__2026-12-22T10_00_00_00_00"
RUN_PREFIX = f"runs/{BUILD_ID}/"
PUBLISHED_AT = "2026-12-22T10:15:00.123456Z"


def fixture_manifest() -> dict:
    return json.loads(MANIFEST_PATH.read_text())


def published_files(manifest: dict | bytes | None = None, **run_changes) -> dict[str, bytes]:
    """The three files by name, with hashes that match unless `run_changes` says otherwise."""
    if manifest is None:
        manifest = MANIFEST_PATH.read_bytes()
    body = manifest if isinstance(manifest, bytes) else json.dumps(manifest).encode()
    files = {"manifest.json": b'{"metadata": {}}', "semantic_manifest.json": body}
    run = {
        "run_label": BUILD_ID.partition("__")[2],
        "run_prefix": RUN_PREFIX,
        "published_at": PUBLISHED_AT,
        "dbt_version": "1.12.6",
        "invocation_id": "00000000-0000-0000-0000-000000000000",
        "files": {
            name: {"sha256": hashlib.sha256(content).hexdigest(), "bytes": len(content)}
            for name, content in files.items()
        },
    } | run_changes
    return files | {"run.json": json.dumps(run).encode()}


def write_published(directory: pathlib.Path, files: dict[str, bytes] | None = None) -> pathlib.Path:
    for name, body in (files or published_files()).items():
        (directory / name).write_bytes(body)
    return directory
