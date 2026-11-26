from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from careline.schemas.care import CareCapability
from careline.schemas.routing import FacilityRecord, GeoPoint, RouteEstimate, SpokenPlace


class FacilitySource(Protocol):
    """Provide directory matches that CareLine is allowed to offer."""

    def matching(self, capability: CareCapability) -> Sequence[FacilityRecord]:
        """Find eligible facilities for the requested care capability.

        Args:
            capability: The care the caller needs
        """
        ...


class SpokenGeocoder(Protocol):
    """Resolve a caller's spoken area and optional landmark to coordinates.

    Only the place is sent, never who the caller is.
    """

    async def geocode(self, spoken_area: str, landmark: str | None) -> SpokenPlace | None:
        """Return coordinates when the caller's spoken location can be resolved.

        Args:
            spoken_area: The area the caller said
            landmark: A landmark the caller said near it, if any
        """
        ...


class RouteMatrix(Protocol):
    """Provide travel estimates for ranking the facility candidates."""

    async def rank(
        self,
        *,
        origin: GeoPoint | None,
        facilities: Sequence[FacilityRecord],
    ) -> Sequence[RouteEstimate]:
        """Order the candidate facilities and attach distance and time where available.

        Args:
            origin: Where the caller is; None keeps the registry order
            facilities: The facilities to rank
        """
        ...
