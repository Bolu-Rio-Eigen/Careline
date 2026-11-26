from __future__ import annotations

from careline.application.errors import ConflictError
from careline.infrastructure.repository import SQLAlchemyCoordinationRepository
from careline.ports.routing import FacilitySource, RouteMatrix, SpokenGeocoder
from careline.schemas.routing import RouteEstimate


class RoutePlanningService:
    """Find eligible facilities for the episode and pick the next candidate when a choice fails."""

    def __init__(
        self,
        repository: SQLAlchemyCoordinationRepository,
        facilities: FacilitySource,
        geocoder: SpokenGeocoder,
        matrix: RouteMatrix,
    ) -> None:
        """Configure routing with episode storage, a directory, a geocoder, and travel estimates.

        Args:
            repository: Storage for episodes and the facilities each caller chose
            facilities: CareLine's facility directory
            geocoder: Turns a spoken area and landmark into a point on the map
            matrix: Ranks facilities by travel from a point
        """

        self._repository = repository
        self._facilities = facilities
        self._geocoder = geocoder
        self._matrix = matrix

    async def rank(self, episode_id: str) -> tuple[RouteEstimate, ...]:
        """Filter facilities for the requested capability and rank the remaining results.

        The caller's position comes from the area and landmark they said;
        without an area, the directory order is kept.

        Args:
            episode_id: The caller's episode

        Raises:
            ConflictError: If the care need has not been recorded
        """

        episode = await self._repository.get_episode(episode_id)
        goal = episode.care_goal
        if goal is None:
            raise ConflictError("the care need must be recorded before ranking facilities")
        location = episode.location
        origin = None
        if location.spoken_area is not None:
            place = await self._geocoder.geocode(location.spoken_area, location.landmark)
            if place is not None:
                origin = place.point
        capable = self._facilities.matching(goal.capability)
        return tuple(await self._matrix.rank(origin=origin, facilities=capable))

    async def next_facility(
        self,
        episode_id: str,
        ranked: tuple[RouteEstimate, ...],
        already_offered: list[str],
    ) -> RouteEstimate | None:
        """Choose the first ranked facility outside the set already offered or chosen.

        Args:
            episode_id: The caller's episode
            ranked: This call's ranking from rank, reused so the map is not asked again
            already_offered: The facilities already offered to the caller on this call

        Returns:
            None when every facility that offers the needed care has been tried
        """

        skipped = set(already_offered)
        skipped.update(await self._repository.list_chosen_facility_ids(episode_id))
        for candidate in ranked:
            if candidate.facility_id not in skipped:
                return candidate
        return None
