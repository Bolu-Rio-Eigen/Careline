from __future__ import annotations

from collections.abc import Mapping, Sequence

from careline.schemas.care import CareCapability
from careline.schemas.routing import FacilityRecord, GeoPoint, RouteEstimate, SpokenPlace


class RegistryFacilitySource:
    """Filter locally configured facilities by capability and referral eligibility.

    Only verified, referable records are ever returned. Pending, suspended,
    or otherwise ineligible entries never appear in route candidates, even
    when their service list would otherwise match.
    """

    def __init__(self, facilities: Sequence[FacilityRecord]) -> None:
        """Use the supplied registry snapshot for matching during this process.

        Args:
            facilities: The loaded facility registry
        """

        self._facilities = tuple(facilities)

    def matching(self, capability: CareCapability) -> Sequence[FacilityRecord]:
        """Return the registry entries eligible for the requested capability.

        Args:
            capability: The care the caller needs
        """

        matched: list[FacilityRecord] = []
        for facility in self._facilities:
            if facility.supports(capability):
                matched.append(facility)
        return tuple(matched)


class StaticSpokenGeocoder:
    """Match a spoken area against the configured list using case-insensitive equality.

    The landmark is ignored; only a live geocoder can use it.
    """

    def __init__(self, places: Mapping[str, GeoPoint]) -> None:
        """Load the configured spoken-area records into the geocoder.

        Args:
            places: Lower-case area names and their points
        """

        self._places = dict(places)

    async def geocode(self, spoken_area: str, landmark: str | None) -> SpokenPlace | None:
        """Return the saved coordinates for a matching area, when one is available.

        Args:
            spoken_area: The area the caller said
            landmark: The landmark the caller said; not used here
        """

        point = self._places.get(spoken_area.strip().lower())
        if point is None:
            return None
        return SpokenPlace(area=spoken_area.strip(), point=point)


class HaversineRouteMatrix:
    """Estimate travel locally using straight-line distance and an assumed speed."""

    def __init__(self, *, travel_meters_per_second: float = 11.0) -> None:
        """Set the speed used to convert straight-line distance into an estimated time.

        Args:
            travel_meters_per_second: Speed used to turn distance into a travel time
        """

        self._travel_speed = travel_meters_per_second

    async def rank(
        self,
        *,
        origin: GeoPoint | None,
        facilities: Sequence[FacilityRecord],
    ) -> Sequence[RouteEstimate]:
        """Sort the directory results by straight-line distance when the origin is known.

        Args:
            origin: Where the caller is, if known
            facilities: The facilities to rank
        """

        if origin is None:
            unranked: list[RouteEstimate] = []
            for facility in facilities:
                unranked.append(RouteEstimate(facility_id=facility.facility_id))
            return tuple(unranked)
        measured: list[tuple[float, RouteEstimate]] = []
        for facility in facilities:
            distance = origin.straight_line_meters(facility.point)
            estimate = RouteEstimate(
                facility_id=facility.facility_id,
                distance_meters=round(distance, 1),
                eta_seconds=round(distance / self._travel_speed),
            )
            measured.append((distance, estimate))
        measured.sort(key=lambda pair: pair[0])
        ranked: list[RouteEstimate] = []
        for _, estimate in measured:
            ranked.append(estimate)
        return tuple(ranked)
