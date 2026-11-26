from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from careline.infrastructure.models import PermissionGrantRow, TriageRow
from careline.schemas.episode import CareEpisode, Triage
from careline.schemas.permissions import LayeredPermissions, PermissionGrant
from careline.schemas.profile import CareLineProfile


def as_utc(value: datetime) -> datetime:
    """Normalize stored timestamps to UTC, including the naive values returned by SQLite.

    Args:
        value: A datetime read from the database, possibly without a time zone
    """

    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def episode_state(episode: CareEpisode) -> dict[str, Any]:
    """Extract the episode fields that belong in the JSON snapshot.

    Args:
        episode: The episode to save
    """

    return episode.model_dump(
        mode="json", exclude={"episode_id", "revision", "permissions", "triage"}
    )


def episode_from_state(
    episode_id: str,
    revision: int,
    state: dict[str, Any],
    permissions: LayeredPermissions,
    triage: Triage | None,
) -> CareEpisode:
    """Combine the JSON snapshot with the separately stored permissions and current triage.

    Args:
        episode_id: The ID of the episode
        revision: The episode's saved revision
        state: The JSON state saved by episode_state
        permissions: The episode's permissions
        triage: The episode's latest triage, or None
    """

    return CareEpisode.model_validate(
        {
            **state,
            "episode_id": episode_id,
            "revision": revision,
            "permissions": permissions,
            "triage": triage,
        }
    )


def triage_from_row(row: TriageRow) -> Triage:
    """Rebuild an application triage record from the saved database columns.

    Args:
        row: The triage's row
    """

    return Triage(
        urgent=row.urgent,
        urgent_probability=row.urgent_probability,
        unclear_probability=row.unclear_probability,
        assessed_at=as_utc(row.assessed_at),
    )


def permissions_from_rows(rows: list[PermissionGrantRow]) -> LayeredPermissions:
    """Rebuild the latest decision for each permission purpose from its rows.

    Args:
        rows: One row per purpose
    """

    permissions = LayeredPermissions()
    for row in rows:
        permissions = permissions.record(
            PermissionGrant(
                purpose=row.purpose,
                decision=row.decision,
                decided_at=as_utc(row.decided_at),
                event_id=row.event_id,
            )
        )
    return permissions


def profile_contacts(profile: CareLineProfile) -> list[dict[str, Any]]:
    """Encode the profile's contact points for the JSON database column.

    Args:
        profile: The profile record to persist
    """

    contacts: list[dict[str, Any]] = profile.model_dump(mode="json")["contacts"]
    return contacts


def profile_from_row(
    user_id: str, display_name: str | None, contacts: list[dict[str, Any]]
) -> CareLineProfile:
    """Return the application profile represented by this database row.

    Args:
        user_id: The CareLine user id
        display_name: The name the caller gave, if any
        contacts: The saved contacts JSON
    """

    return CareLineProfile.model_validate(
        {"careline_user_id": user_id, "display_name": display_name, "contacts": contacts}
    )
