from __future__ import annotations

import math
from datetime import datetime
from enum import StrEnum
from typing import Annotated

from pydantic import Field, model_validator

from careline.schemas.base import Schema
from careline.schemas.care import CareCapability


class GeoPoint(Schema):
    """Represent latitude and longitude in degrees."""

    latitude: float
    longitude: float

    def straight_line_meters(self, other: GeoPoint) -> float:
        """Calculate the distance between two points without using a road network.

        Args:
            other: The point to measure to
        """

        earth_radius = 6_371_000.0
        first_latitude = math.radians(self.latitude)
        second_latitude = math.radians(other.latitude)
        latitude_change = math.radians(other.latitude - self.latitude)
        longitude_change = math.radians(other.longitude - self.longitude)
        haversine = (
            math.sin(latitude_change / 2) ** 2
            + math.cos(first_latitude)
            * math.cos(second_latitude)
            * math.sin(longitude_change / 2) ** 2
        )
        return 2 * earth_radius * math.asin(math.sqrt(haversine))


class VerificationStatus(StrEnum):
    """Track whether each facility entry has passed the review required for matching."""

    VERIFIED = "verified"
    PENDING = "pending"


class AvailabilityChannel(StrEnum):
    """Identify the source CareLine uses to check a facility's availability."""

    DASHBOARD = "dashboard"
    LOCAL_SIMULATION = "local_simulation"
    REGISTERED_WORKER_VOICE = "registered_worker_voice"


class FacilityReferralStatus(StrEnum):
    """Track whether the directory entry currently allows new referrals."""

    ACTIVE = "active"
    SUSPENDED = "suspended"


class OperationMode(StrEnum):
    """Distinguish demo fixtures from onboarded providers in the registry."""

    DEMO = "demo"
    PROVIDER_BACKED = "provider_backed"


class CapabilitySource(StrEnum):
    """Identify the evidence source for a facility's configured clinical capabilities."""

    OPERATOR_REVIEW = "operator_review"
    SIMULATED = "simulated"


class FacilityDataSource(StrEnum):
    """Identify where the directory's public location and contact fields came from."""

    GOOGLE_PLACES = "google_places"
    MANUAL_REVIEW = "manual_review"
    DEMO = "demo"


class FacilityRecord(Schema):
    """Represent one operator-managed facility entry used in routing.

    Google Maps facts never prove what a facility can do: the services,
    24-hour care and referral status are reviewed by hand.
    """

    facility_id: Annotated[str, Field(min_length=1, max_length=64, pattern=r"^FAC-[A-Z0-9\-]+$")]
    name: Annotated[str, Field(min_length=1, max_length=160)]
    google_place_id: Annotated[str, Field(min_length=1, max_length=128)] | None = None
    address: Annotated[str, Field(min_length=1, max_length=300)]
    latitude: Annotated[float, Field(ge=-90, le=90)]
    longitude: Annotated[float, Field(ge=-180, le=180)]
    services: tuple[CareCapability, ...]
    verification_status: VerificationStatus
    verified_at: datetime | None = None
    emergency_24h: bool = False
    availability_channel: AvailabilityChannel = AvailabilityChannel.DASHBOARD
    referral_status: FacilityReferralStatus = FacilityReferralStatus.ACTIVE
    contact_phone: Annotated[str, Field(min_length=7, max_length=20)] | None = None
    doctor_email: Annotated[str, Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")] | None = None
    operation_mode: OperationMode = OperationMode.DEMO
    last_reviewed_at: datetime | None = None
    google_maps_uri: Annotated[str, Field(min_length=1, max_length=500)] | None = None
    source: FacilityDataSource | None = None
    google_data_checked_at: datetime | None = None
    capability_source: CapabilitySource = CapabilitySource.SIMULATED

    @model_validator(mode="after")
    def _check_review_state(self) -> FacilityRecord:
        """Validate that the entry's referral settings agree with its review state."""

        if self.verification_status is VerificationStatus.VERIFIED:
            if self.verified_at is None:
                if self.last_reviewed_at is None:
                    raise ValueError("a verified entry requires verified_at or last_reviewed_at")
        else:
            if self.services:
                raise ValueError("a non-verified entry cannot list services for routing")
            if self.referral_status is not FacilityReferralStatus.SUSPENDED:
                raise ValueError("a non-verified entry must have referral_status=suspended")
        if self.referral_status is FacilityReferralStatus.ACTIVE:
            if not self.services:
                raise ValueError("referral support requires a verified entry with services")
        if self.operation_mode is OperationMode.DEMO:
            if self.capability_source is not CapabilitySource.SIMULATED:
                raise ValueError("demo facilities must use simulated capabilities")
        if self.operation_mode is OperationMode.PROVIDER_BACKED:
            if self.capability_source is not CapabilitySource.OPERATOR_REVIEW:
                raise ValueError(
                    "provider-backed facilities require operator-reviewed capabilities"
                )
        if self.source is FacilityDataSource.GOOGLE_PLACES:
            if self.google_place_id is None:
                raise ValueError("Google-sourced facilities require a place ID")
            if self.google_maps_uri is None:
                raise ValueError("Google-sourced facilities require a Maps URI")
            if self.google_data_checked_at is None:
                raise ValueError("Google-sourced facilities require a data-check timestamp")
        return self

    @property
    def point(self) -> GeoPoint:
        """Return the coordinates encoded in the facility entry."""

        return GeoPoint(latitude=self.latitude, longitude=self.longitude)

    def supports(self, capability: CareCapability) -> bool:
        """Check whether the facility meets the rules for offering the requested capability.

        Args:
            capability: The care the caller needs
        """

        if self.referral_status is not FacilityReferralStatus.ACTIVE:
            return False
        return capability in self.services


class SpokenPlace(Schema):
    """Map a spoken area from the caller to its configured coordinates."""

    area: str
    point: GeoPoint


class RouteEstimate(Schema):
    """Store the estimated distance and travel time for one candidate facility."""

    facility_id: str
    distance_meters: float | None = None
    eta_seconds: float | None = None
