"""Every test here runs on one Gold, the one in `fixtures/history.py`."""

from __future__ import annotations

import datetime as dt
import os
import pathlib

import pytest
from fixtures.history import FAILED_EXPORTS, FIRST_EXPORT, LAST_EXPORT, NAME

from governed_metrics_mcp.__main__ import DEFAULT_TRINO_DIR
from governed_metrics_mcp.server.warehouse import connect_readonly

SECRETS_DIR = pathlib.Path(os.environ.get("GMM_TRINO_SECRETS_DIR", DEFAULT_TRINO_DIR)).expanduser()
EXPORT_DAYS = "iceberg_readonly.bioguardia_shared.mart_bioguardia_export_days"


@pytest.fixture(scope="session", autouse=True)
def expected_gold() -> None:
    """Fail every test, with one message, when the Gold is not the history the dates are from."""
    if not (SECRETS_DIR / "password").is_file():
        pytest.skip(f"no Trino credentials in {SECRETS_DIR}")
    cursor = connect_readonly(
        SECRETS_DIR,
        os.environ.get("GMM_TRINO_HOST", "localhost"),
        int(os.environ.get("GMM_TRINO_PORT", "8443")),
    ).cursor()
    cursor.execute(
        f"SELECT export_date, drop_landed FROM {EXPORT_DAYS} WHERE source_id = 'bioguardia_ops'"  # noqa: S608
    )
    found = {day: landed for day, landed in cursor.fetchall()}
    days = (LAST_EXPORT - FIRST_EXPORT).days + 1
    expected = {
        day: day not in FAILED_EXPORTS
        for day in (FIRST_EXPORT + dt.timedelta(days=n) for n in range(days))
    }
    if found != expected:
        failed = ", ".join(str(day) for day, landed in sorted(found.items()) if not landed)
        pytest.fail(
            f"these tests expect {NAME}; this Gold has export days from {min(found, default=None)}"
            f" to {max(found, default=None)}, failed: {failed or 'none'}",
            pytrace=False,
        )
