from __future__ import annotations

import os
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from pydantic import ValidationError
from sqlalchemy import create_engine

from careline.config import Settings
from careline.facility_registry import load_facility_registry
from careline.infrastructure.models import Base
from careline.schemas.care import CareCapability
from careline.schemas.routing import FacilityRecord
from tests.conftest import ROOT


def test_production_refuses_to_start_with_development_settings() -> None:
    with pytest.raises(ValidationError) as refused:
        Settings(_env_file=None, environment="production")  # type: ignore[call-arg]

    message = str(refused.value)
    for required in (
        "CALLER_LOOKUP_HMAC_SECRET",
        "FACILITY_CALLING_ENABLED=true",
        "TELEPHONY_CALLBACK_ENABLED=true",
        "ROUTING_PROVIDER=google",
        "SMS_API_TOKEN",
        "postgresql+asyncpg",
    ):
        assert required in message


def test_the_sample_registry_loads_with_no_phone_numbers() -> None:
    facilities = load_facility_registry(str(ROOT / "data" / "facility_registry.json"))

    assert facilities
    for facility in facilities:
        assert facility.contact_phone is None


def test_an_unverified_facility_cannot_list_services() -> None:
    entry: dict[str, Any] = {
        "facility_id": "FAC-TEST",
        "name": "Test clinic",
        "address": "1 Test Road, Lagos",
        "latitude": 6.5,
        "longitude": 3.3,
        "services": [CareCapability.MATERNITY_URGENT.value],
        "verification_status": "pending",
        "referral_status": "suspended",
    }

    with pytest.raises(ValidationError, match="non-verified"):
        FacilityRecord.model_validate(entry)


def test_the_migration_builds_exactly_the_tables_in_the_code(tmp_path: Path) -> None:
    database = tmp_path / "migrated.db"
    environment = dict(os.environ)
    environment["DATABASE_URL"] = f"sqlite+aiosqlite:///{database}"
    alembic_ini = str(ROOT / "alembic.ini")
    # Use an empty working directory so Alembic loads only the settings supplied by this test.
    for step in (["upgrade", "head"], ["downgrade", "base"], ["upgrade", "head"]):
        subprocess.run(
            ["alembic", "-c", alembic_ini, *step],
            cwd=tmp_path,
            env=environment,
            check=True,
            capture_output=True,
        )

    with create_engine(f"sqlite:///{database}").connect() as connection:
        differences = compare_metadata(MigrationContext.configure(connection), Base.metadata)
    tables = sqlite3.connect(database).execute(
        "select count(*) from sqlite_master where type='table' and name != 'alembic_version'"
    )

    assert differences == []
    assert tables.fetchone() == (len(Base.metadata.tables),)
