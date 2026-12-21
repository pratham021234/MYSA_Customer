"""Database infrastructure tests (unit + optional live PostgreSQL integration)."""

from __future__ import annotations

import os

import pytest
from sqlalchemy import text

from app.db.session import DatabaseManager
from tests.conftest import make_test_settings


def test_database_probe_reports_unavailable_without_fabricating_success() -> None:
    settings = make_test_settings(
        DATABASE_URL="postgresql+psycopg://mysa:test@127.0.0.1:59999/mysa_unreachable",
        DB_POOL_TIMEOUT_SECONDS=1,
    )
    manager = DatabaseManager(settings)
    try:
        result = manager.check_connection()
        assert result.status == "unavailable"
        assert result.error is not None
        assert "test@" not in result.error
    finally:
        manager.dispose()


@pytest.mark.integration
def test_live_postgresql_connection_and_session() -> None:
    live_url = os.environ.get("TEST_DATABASE_URL")
    if not live_url:
        pytest.skip("Set TEST_DATABASE_URL to run live PostgreSQL integration test.")

    settings = make_test_settings(DATABASE_URL=live_url)
    manager = DatabaseManager(settings)
    try:
        probe = manager.check_connection()
        assert probe.status == "ok", f"PostgreSQL check failed: {probe.error}"

        gen = manager.session()
        session = next(gen)
        value = session.execute(text("SELECT 1")).scalar_one()
        assert value == 1
        with pytest.raises(StopIteration):
            next(gen)
    finally:
        manager.dispose()
