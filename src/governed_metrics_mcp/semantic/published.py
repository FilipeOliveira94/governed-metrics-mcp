"""The files ODP publishes per Gold build, checked against the hashes in `run.json`.

The layout is in ODP's `docs/architecture/dbt-artifacts.md`. Both the server and
`scripts/fetch_manifest.py` read through this module.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import pathlib
import re
from dataclasses import dataclass

from governed_metrics_mcp.semantic.manifest import ManifestError

RUN_FILE = "run.json"
MANIFEST_FILE = "manifest.json"
SEMANTIC_MANIFEST_FILE = "semantic_manifest.json"

# runs/<UTC stamp>__<run label>/ . ODP replaces every other character of a label with "_".
_RUN_PREFIX = re.compile(r"runs/([0-9]{8}T[0-9]{6}Z__[A-Za-z0-9._-]+)/")


@dataclass(frozen=True)
class Build:
    """The ODP Gold build a manifest comes from."""

    id: str
    published_at: dt.datetime


@dataclass(frozen=True)
class PublishedRun:
    """A parsed `run.json`."""

    build: Build
    run_prefix: str
    sha256: dict[str, str]

    def verify(self, name: str, body: bytes) -> bytes:
        """`body`, if it is the file `name` of this build."""
        if name not in self.sha256:
            raise ManifestError(f"{RUN_FILE} has no sha256 for {name}")
        if hashlib.sha256(body).hexdigest() != self.sha256[name]:
            raise ManifestError(f"{name} does not match its sha256 in {RUN_FILE}: fetch both again")
        return body


def parse_run(body: bytes) -> PublishedRun:
    try:
        doc = json.loads(body)
        run_prefix = doc["run_prefix"]
        published_at = dt.datetime.fromisoformat(doc["published_at"])
        sha256 = {name: entry["sha256"] for name, entry in doc["files"].items()}
        match = _RUN_PREFIX.fullmatch(run_prefix)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ManifestError(f"{RUN_FILE} is not valid: {type(exc).__name__}: {exc}") from exc
    if match is None:
        raise ManifestError(f"{RUN_FILE} is not valid: unexpected run_prefix")
    if published_at.tzinfo is None:
        raise ManifestError(f"{RUN_FILE} is not valid: published_at has no UTC offset")
    return PublishedRun(Build(match[1], published_at), run_prefix, sha256)


def _read(directory: pathlib.Path, name: str) -> bytes:
    try:
        return (directory / name).read_bytes()
    except OSError as exc:
        raise ManifestError(f"cannot read {directory / name}: {exc.strerror}") from exc


def read_run(directory: pathlib.Path) -> PublishedRun:
    return parse_run(_read(directory, RUN_FILE))


def read_published(directory: pathlib.Path, run: PublishedRun, name: str) -> bytes:
    """One published file from a local copy, refused unless it belongs to the run's build."""
    return run.verify(name, _read(directory, name))
