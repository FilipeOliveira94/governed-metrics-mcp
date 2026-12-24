"""Writes a published build to a folder, laid out as ODP's `latest/`, from the fixture manifest."""

from __future__ import annotations

import hashlib
import json
import pathlib

from fixtures.proof import MANIFEST_PATH

# From the `dbt parse` that wrote the semantic manifest too (ODP `f9d5c19`, 2026-12-23), cut to
# what `semantic/lineage.py` reads: the BioGuardia Gold models, everything upstream of them, each
# one's parents, and the tests that a zone's id and code are unique (from the published build
# `20261223T145725Z__good`).
DBT_MANIFEST_PATH = MANIFEST_PATH.with_name("manifest.json")

BUILD_ID = "20261222T101500Z__manual__2026-12-22T10_00_00_00_00"
RUN_PREFIX = f"runs/{BUILD_ID}/"
PUBLISHED_AT = "2026-12-22T10:15:00.123456Z"


def fixture_manifest() -> dict:
    return json.loads(MANIFEST_PATH.read_text())


def dbt_manifest() -> dict:
    return json.loads(DBT_MANIFEST_PATH.read_text())


def published_files(
    manifest: dict | bytes | None = None, *, dbt: dict | bytes | None = None, **run_changes
) -> dict[str, bytes]:
    """The three files by name, with hashes that match unless `run_changes` says otherwise."""
    if manifest is None:
        manifest = MANIFEST_PATH.read_bytes()
    body = manifest if isinstance(manifest, bytes) else json.dumps(manifest).encode()
    if dbt is None:
        dbt = DBT_MANIFEST_PATH.read_bytes()
    dbt_body = dbt if isinstance(dbt, bytes) else json.dumps(dbt).encode()
    files = {"manifest.json": dbt_body, "semantic_manifest.json": body}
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
