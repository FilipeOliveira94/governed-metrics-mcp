"""Copy ODP's latest published manifest files from MinIO to a local folder.

Run: `make fetch-manifest`. It needs the ODP stack running and only reads from it. ODP has no
read-only user for the bucket yet, so `mc` runs inside the MinIO container with the credentials
already there: they never reach this machine's files, arguments or output.
"""

from __future__ import annotations

import pathlib
import subprocess
import sys
import tempfile
from collections.abc import Callable

from governed_metrics_mcp.semantic.catalog import load_catalog
from governed_metrics_mcp.semantic.manifest import ManifestError
from governed_metrics_mcp.semantic.published import (
    MANIFEST_FILE,
    RUN_FILE,
    SEMANTIC_MANIFEST_FILE,
    Build,
    parse_run,
)

CONTAINER = "odp-minio"
BUCKET = "odp-dbt-artifacts"
FILES = (MANIFEST_FILE, SEMANTIC_MANIFEST_FILE)
READ_TIMEOUT_S = 60

# The key arrives as $1, never as shell text.
MC_CAT = 'MC_HOST_odp="http://$MINIO_ROOT_USER:$MINIO_ROOT_PASSWORD@127.0.0.1:9000" mc cat "odp/$1"'

ReadKey = Callable[[str], bytes]


def read_from_minio(key: str) -> bytes:
    command = ["docker", "exec", CONTAINER, "sh", "-c", MC_CAT, "sh", f"{BUCKET}/{key}"]
    try:
        result = subprocess.run(  # noqa: S603
            command, capture_output=True, check=False, timeout=READ_TIMEOUT_S
        )
    except subprocess.TimeoutExpired:
        raise ManifestError(f"no answer from {CONTAINER} in {READ_TIMEOUT_S} s") from None
    if result.returncode != 0:
        # mc's own message is left out: it can quote the URL that holds the password.
        raise ManifestError(
            f"could not read {key} from {CONTAINER} (exit code {result.returncode}). Check that"
            " the container runs, that ODP has published a build, and that the MinIO password"
            " has no URL characters such as @, / or #"
        )
    return result.stdout


def fetch(read: ReadKey, destination: pathlib.Path) -> Build:
    """Replace `destination` with the latest build, once the server is known to accept it."""
    destination = destination.expanduser().resolve()
    if destination.exists():
        if not destination.is_dir():
            raise ManifestError(f"{destination} is not a folder")
        if others := sorted({p.name for p in destination.iterdir()} - {RUN_FILE, *FILES}):
            raise ManifestError(f"{destination} holds other files ({others[0]}): not replacing it")

    run_body = read(f"latest/{RUN_FILE}")
    run = parse_run(run_body)
    # The run's own folder never changes, while latest/ can be mid-publish.
    bodies = {name: run.verify(name, read(run.run_prefix + name)) for name in FILES}
    bodies[RUN_FILE] = run_body

    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as scratch:
        new, old = pathlib.Path(scratch, "new"), pathlib.Path(scratch, "old")
        new.mkdir()
        for name, body in bodies.items():
            (new / name).write_bytes(body)
        load_catalog(new)
        if destination.exists():
            destination.rename(old)
        try:
            new.rename(destination)
        except OSError:
            if old.exists():
                old.rename(destination)
            raise
    return run.build


def main(arguments: list[str]) -> int:
    if len(arguments) != 1:
        print("usage: fetch_manifest.py <folder>", file=sys.stderr)
        return 2
    try:
        build = fetch(read_from_minio, pathlib.Path(arguments[0]))
    except (ManifestError, OSError) as exc:
        print(f"fetch-manifest: {exc}", file=sys.stderr)
        return 1
    print(f"fetched build {build.id}, published {build.published_at.isoformat()}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
