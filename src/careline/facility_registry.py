from __future__ import annotations

import json
from pathlib import Path

from careline.schemas.routing import FacilityRecord


def load_facility_registry(path: str) -> tuple[FacilityRecord, ...]:
    """Load the operator's facility registry and validate each record before routing uses it.

    Each entry is validated as a FacilityRecord, and no two entries may share
    a facility id or a Google place id.

    Args:
        path: The registry JSON file
    """

    raw_entries = json.loads(Path(path).read_text(encoding="utf-8"))
    facilities: list[FacilityRecord] = []
    seen_ids: set[str] = set()
    seen_place_ids: set[str] = set()
    for raw_entry in raw_entries:
        facility = FacilityRecord.model_validate(raw_entry)
        if facility.facility_id in seen_ids:
            raise ValueError(f"duplicate facility_id {facility.facility_id!r}")
        seen_ids.add(facility.facility_id)
        if facility.google_place_id is not None:
            if facility.google_place_id in seen_place_ids:
                raise ValueError(f"duplicate google_place_id {facility.google_place_id!r}")
            seen_place_ids.add(facility.google_place_id)
        facilities.append(facility)
    if not facilities:
        raise ValueError("Facility registry cannot be empty")
    return tuple(facilities)
