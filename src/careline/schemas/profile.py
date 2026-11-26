from __future__ import annotations

from enum import StrEnum

from careline.schemas.base import Schema


class ContactChannel(StrEnum):
    """Identify the contact method stored on a caller profile."""

    PHONE = "phone"


class ContactPoint(Schema):
    """Store one contact value and whether it should be preferred."""

    channel: ContactChannel
    value: str
    is_primary: bool = False


class CareLineProfile(Schema):
    """Keep the saved caller's display name and contact points for future calls."""

    careline_user_id: str
    display_name: str | None
    contacts: tuple[ContactPoint, ...]

    @property
    def primary_phone(self) -> str | None:
        """Resolve the marked primary phone number, falling back to the first phone contact."""

        phone = None
        for contact in self.contacts:
            if contact.channel is ContactChannel.PHONE:
                if contact.is_primary:
                    return contact.value
                if phone is None:
                    phone = contact.value
        return phone
