from careline.application.audit import audit_event
from careline.application.episodes import CareEpisodeService
from careline.application.errors import SafetyGateError
from careline.application.policy import PolicyEnforcer
from careline.infrastructure.repository import SQLAlchemyCoordinationRepository
from careline.ports.system import Clock, IdFactory
from careline.schemas.commands import ConfirmCallerIdentity, SaveCallerDetails
from careline.schemas.episode import IdentityStatus
from careline.schemas.events import EpisodeActor, EpisodeEventType
from careline.schemas.permissions import PermissionPurpose
from careline.schemas.policy import CareAction, PolicyContext
from careline.schemas.profile import CareLineProfile, ContactChannel, ContactPoint


class CareProfileService:
    """Look up saved callers and store contact details when permission is granted."""

    def __init__(
        self,
        episodes: CareEpisodeService,
        repository: SQLAlchemyCoordinationRepository,
        policy: PolicyEnforcer,
        clock: Clock,
        ids: IdFactory,
    ) -> None:
        """Set up profile changes with episode state, the repository, and the authorization service.

        Args:
            episodes: Care episodes, to read the caller and confirm a new account
            repository: Storage for CareLine profiles
            policy: Checks the caller's permission to keep their details
            clock: Source of the current time
            ids: Generator for new account and audit event ids
        """

        self._episodes = episodes
        self._repository = repository
        self._policy = policy
        self._clock = clock
        self._ids = ids

    async def save_caller_details(
        self, command: SaveCallerDetails, *, actor: EpisodeActor
    ) -> CareLineProfile:
        """Persist the current call's phone number and any supplied name on the caller's profile.

        A caller without a confirmed CareLine account gets a new one, and the
        episode records them as its confirmed caller: they are the person on
        this phone. The number becomes the primary contact unless the profile
        already has one, and its hashed form is saved so CareLine can ask for
        the caller by name when they phone from it again. The caller's permission to
        keep their details must already be recorded.

        Args:
            command: The episode, the number the caller is calling from, and their name
            actor: The agent saving the details

        Raises:
            SafetyGateError: If the caller has not given permission to keep their details
        """

        episode = await self._episodes.get(command.episode_id)
        if not episode.permissions.allows(PermissionPurpose.PROFILE_PERSISTENCE):
            raise SafetyGateError("the caller has not given permission to keep their details")
        caller = episode.caller
        if caller.identity_status is not IdentityStatus.CONFIRMED:
            episode = await self._episodes.confirm_caller_identity(
                ConfirmCallerIdentity(
                    episode_id=command.episode_id,
                    careline_user_id=self._ids.new("careline-user"),
                ),
                actor=actor,
            )
            caller = episode.caller
        assert caller.careline_user_id is not None
        await self._policy.require(
            CareAction.SAVE_PROFILE,
            PolicyContext(
                episode=episode,
                actor=actor,
                requested_profile_user_id=caller.careline_user_id,
            ),
        )
        profile = await self._repository.get_profile(caller.careline_user_id)
        if profile is None:
            profile = CareLineProfile(
                careline_user_id=caller.careline_user_id, display_name=None, contacts=()
            )
        contacts: list[ContactPoint] = []
        has_number = False
        has_primary = False
        for contact in profile.contacts:
            contacts.append(contact)
            if contact.value == command.phone_number:
                has_number = True
            if contact.is_primary:
                has_primary = True
        if not has_number:
            contacts.append(
                ContactPoint(
                    channel=ContactChannel.PHONE,
                    value=command.phone_number,
                    is_primary=not has_primary,
                )
            )
        display_name = profile.display_name
        if command.name is not None:
            display_name = command.name
        saved = CareLineProfile(
            careline_user_id=caller.careline_user_id,
            display_name=display_name,
            contacts=tuple(contacts),
        )
        await self._repository.commit_profile(
            saved,
            caller.phone_lookup_key,
            audit_event(
                ids=self._ids,
                clock=self._clock,
                episode_id=command.episode_id,
                event_type=EpisodeEventType.PROFILE_SAVED,
                actor=actor,
                payload={"careline_user_id": caller.careline_user_id},
            ),
        )
        return saved

    async def find_saved_caller(self, episode_id: str) -> CareLineProfile | None:
        """Look up a saved profile using the episode's hashed incoming phone number.

        LiveKit gives the agent the caller's number, and the episode holds its
        hashed form. The profile is only who saved the number: on a shared
        phone the person calling may be someone else, so the caller must say
        it is them before the episode is linked to the profile.

        Args:
            episode_id: The new call's episode

        Returns:
            The profile saved under the number, or None if CareLine has none
        """

        episode = await self._episodes.get(episode_id)
        return await self._repository.find_profile_by_phone(episode.caller.phone_lookup_key)
