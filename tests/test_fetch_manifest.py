"""GMM-7: the fetch script replaces the local copy only with a complete, checked build.

MinIO is a dict here. `docker` is a stand-in script; the real container is never called.
"""

from __future__ import annotations

import pathlib
import subprocess
import sys

import pytest
from fixtures.published import BUILD_ID, RUN_PREFIX, published_files, write_published

from governed_metrics_mcp.semantic.catalog import load_catalog
from governed_metrics_mcp.semantic.manifest import ManifestError

SCRIPTS = pathlib.Path(__file__).parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import fetch_manifest  # noqa: E402

SECRET = "planted-root-password"  # noqa: S105


def bucket(files: dict[str, bytes]) -> dict[str, bytes]:
    """The keys of one build; latest/ holds only run.json, so reading more from it fails."""
    run = {"latest/run.json": files["run.json"]}
    return run | {RUN_PREFIX + name: body for name, body in files.items()}


def reader(objects: dict[str, bytes]):
    def read(key: str) -> bytes:
        if key not in objects:
            raise ManifestError(f"could not read {key}")
        return objects[key]

    return read


def contents(folder: pathlib.Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in folder.iterdir()}


@pytest.fixture
def old_copy(tmp_path) -> pathlib.Path:
    folder = tmp_path / "latest"
    folder.mkdir()
    old = published_files(run_prefix="runs/20261201T000000Z__old/")
    return write_published(folder, old)


def test_a_fetched_build_replaces_the_old_copy_and_loads(old_copy) -> None:
    files = published_files()
    build = fetch_manifest.fetch(reader(bucket(files)), old_copy)

    assert build.id == BUILD_ID
    assert contents(old_copy) == files
    assert load_catalog(old_copy).build.id == BUILD_ID
    assert [p.name for p in old_copy.parent.iterdir()] == ["latest"]  # no leftovers


def test_a_first_fetch_creates_the_folder(tmp_path) -> None:
    fetch_manifest.fetch(reader(bucket(published_files())), tmp_path / "a" / "latest")
    assert contents(tmp_path / "a" / "latest") == published_files()


@pytest.mark.parametrize(
    ("objects", "reason"),
    [
        ({}, "could not read latest/run.json"),
        (
            bucket(published_files()) | {RUN_PREFIX + "manifest.json": b"other"},
            "manifest.json does not match",
        ),
        (
            {k: v for k, v in bucket(published_files()).items() if "semantic" not in k},
            "could not read .*semantic_manifest.json",
        ),
        (bucket(published_files(run_prefix="runs/$(id)/")), "unexpected run_prefix"),
        # Complete, but the server would not start on it.
        (bucket(published_files(b"{}")), "not a valid semantic manifest"),
    ],
    ids=["nothing_published", "hash_mismatch", "missing_file", "bad_run_prefix", "unusable"],
)
def test_a_failed_fetch_keeps_the_old_copy(old_copy, objects, reason) -> None:
    before = contents(old_copy)
    with pytest.raises(ManifestError, match=reason):
        fetch_manifest.fetch(reader(objects), old_copy)
    assert contents(old_copy) == before


def test_a_folder_with_other_files_is_not_replaced(old_copy) -> None:
    (old_copy / "notes.txt").write_text("mine")
    before = contents(old_copy)
    with pytest.raises(ManifestError, match="holds other files"):
        fetch_manifest.fetch(reader(bucket(published_files())), old_copy)
    assert contents(old_copy) == before


@pytest.fixture
def fake_docker(tmp_path, monkeypatch) -> pathlib.Path:
    """`docker exec <container> <command>` runs the command here, with a stand-in `mc`."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "docker").write_text('#!/bin/sh\necho "$@" > "$0.args"\nshift 2\nexec "$@"\n')
    (bin_dir / "mc").write_text('#!/bin/sh\nprintf "%s %s" "$MC_HOST_odp" "$*"\n')
    for tool in bin_dir.iterdir():
        tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    monkeypatch.setenv("MINIO_ROOT_USER", "root")
    monkeypatch.setenv("MINIO_ROOT_PASSWORD", SECRET)
    return bin_dir


def test_the_credentials_stay_inside_the_container(fake_docker) -> None:
    # The stand-in mc prints its host setting and arguments; the container's shell filled them in.
    assert (
        fetch_manifest.read_from_minio("latest/run.json").decode()
        == f"http://root:{SECRET}@127.0.0.1:9000 cat odp/odp-dbt-artifacts/latest/run.json"
    )
    arguments = (fake_docker / "docker.args").read_text()
    assert "exec odp-minio" in arguments
    assert SECRET not in arguments


def test_a_stalled_container_is_reported(fake_docker, monkeypatch) -> None:
    (fake_docker / "docker").write_text("#!/bin/sh\nexec sleep 30\n")
    monkeypatch.setattr(fetch_manifest, "READ_TIMEOUT_S", 0.2)
    with pytest.raises(ManifestError, match="no answer from odp-minio"):
        fetch_manifest.read_from_minio("latest/run.json")


def test_a_failed_read_does_not_repeat_what_mc_printed(fake_docker, tmp_path) -> None:
    """The whole script, as make runs it. The stand-in mc fails and prints the password."""
    (fake_docker / "mc").write_text('#!/bin/sh\necho "bad host $MC_HOST_odp" >&2\nexit 1\n')
    result = subprocess.run(  # noqa: S603
        [sys.executable, str(SCRIPTS / "fetch_manifest.py"), str(tmp_path / "latest")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert result.stderr.startswith("fetch-manifest: could not read latest/run.json")
    assert SECRET not in result.stdout + result.stderr
    assert not (tmp_path / "latest").exists()
