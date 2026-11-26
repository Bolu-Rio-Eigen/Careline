from __future__ import annotations

from collections.abc import Sequence

import httpx

from careline.schemas.routing import FacilityRecord, GeoPoint, RouteEstimate, SpokenPlace

PLACES_SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"
ROUTE_MATRIX_URL = "https://routes.googleapis.com/distanceMatrix/v2:computeRouteMatrix"
# Shortlist candidates by straight-line distance before requesting driving estimates.
# Google bills the route matrix by the number of destinations evaluated.
ROAD_CHECK_COUNT = 10


class GooglePlacesGeocoder:
    """Resolve the caller's spoken location through Google Places text search."""

    def __init__(self, client: httpx.AsyncClient, api_key: str) -> None:
        """Use the shared HTTP client and the configured Google Maps key for geocoding.

        Args:
            client: Shared HTTP client for Google calls
            api_key: Google Maps API key with the Places API (New) enabled
        """

        self._client = client
        self._api_key = api_key

    async def geocode(self, spoken_area: str, landmark: str | None) -> SpokenPlace | None:
        """Return the coordinates for the spoken place when the provider finds a match.

        Args:
            spoken_area: The area the caller said, for example "Ogba"
            landmark: A landmark the caller said, for example "Ikeja City Mall"
        """

        query = spoken_area
        if landmark is not None:
            query = f"{landmark}, {spoken_area}"
        response = await self._client.post(
            PLACES_SEARCH_URL,
            headers={"X-Goog-Api-Key": self._api_key, "X-Goog-FieldMask": "places.location"},
            json={"textQuery": query, "regionCode": "NG", "pageSize": 1},
        )
        response.raise_for_status()
        places = response.json().get("places")
        if not places:
            return None
        location = places[0]["location"]
        return SpokenPlace(
            area=spoken_area.strip(),
            point=GeoPoint(
                latitude=float(location["latitude"]), longitude=float(location["longitude"])
            ),
        )


class GoogleRoutesMatrix:
    """Use Google's route matrix to rank candidates by estimated driving time in traffic."""

    def __init__(self, client: httpx.AsyncClient, api_key: str) -> None:
        """Use the shared HTTP client and Google Maps key for travel estimates.

        Args:
            client: Shared HTTP client for Google calls
            api_key: Google Maps API key with the Routes API enabled
        """

        self._client = client
        self._api_key = api_key

    async def rank(
        self,
        *,
        origin: GeoPoint | None,
        facilities: Sequence[FacilityRecord],
    ) -> Sequence[RouteEstimate]:
        """Order the facility candidates using the available Google driving estimates.

        The nearest facilities by straight line are checked by road and
        ordered by driving time. Facilities with no road route, and those too
        far to check, follow in straight-line order without distance or time.
        With no origin, the directory order is kept.

        Args:
            origin: Where the caller is, if known
            facilities: The facilities to rank
        """

        if origin is None:
            unranked: list[RouteEstimate] = []
            for facility in facilities:
                unranked.append(RouteEstimate(facility_id=facility.facility_id))
            return tuple(unranked)
        by_straight_line = sorted(
            facilities, key=lambda facility: origin.straight_line_meters(facility.point)
        )
        checked = by_straight_line[:ROAD_CHECK_COUNT]
        destinations: list[dict[str, object]] = []
        for facility in checked:
            destinations.append(
                {
                    "waypoint": {
                        "location": {
                            "latLng": {
                                "latitude": facility.point.latitude,
                                "longitude": facility.point.longitude,
                            }
                        }
                    }
                }
            )
        response = await self._client.post(
            ROUTE_MATRIX_URL,
            headers={
                "X-Goog-Api-Key": self._api_key,
                "X-Goog-FieldMask": (
                    "originIndex,destinationIndex,status,condition,distanceMeters,duration"
                ),
            },
            json={
                "origins": [
                    {
                        "waypoint": {
                            "location": {
                                "latLng": {
                                    "latitude": origin.latitude,
                                    "longitude": origin.longitude,
                                }
                            }
                        }
                    }
                ],
                "destinations": destinations,
                "travelMode": "DRIVE",
                "routingPreference": "TRAFFIC_AWARE",
            },
        )
        response.raise_for_status()
        routed: list[tuple[float, RouteEstimate]] = []
        routed_ids: set[str] = set()
        for element in response.json():
            if element["status"].get("code", 0) != 0:
                raise RuntimeError(f"Google Routes could not check a facility: {element['status']}")
            if element["condition"] != "ROUTE_EXISTS":
                continue
            facility = checked[element["destinationIndex"]]
            seconds = float(element["duration"].removesuffix("s"))
            estimate = RouteEstimate(
                facility_id=facility.facility_id,
                distance_meters=float(element["distanceMeters"]),
                eta_seconds=seconds,
            )
            routed.append((seconds, estimate))
            routed_ids.add(facility.facility_id)
        routed.sort(key=lambda pair: pair[0])
        ranked: list[RouteEstimate] = []
        for _, estimate in routed:
            ranked.append(estimate)
        for facility in by_straight_line:
            if facility.facility_id not in routed_ids:
                ranked.append(RouteEstimate(facility_id=facility.facility_id))
        return tuple(ranked)
