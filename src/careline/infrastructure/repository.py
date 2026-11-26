from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from careline.infrastructure.database import Database
from careline.infrastructure.mappers import (
    as_utc,
    episode_from_state,
    episode_state,
    permissions_from_rows,
    profile_contacts,
    profile_from_row,
    triage_from_row,
)
from careline.infrastructure.models import (
    AcceptedDestinationRow,
    Base,
    CallbackRequestRow,
    CallerNumberRow,
    CareEpisodeRow,
    CareProfileRow,
    CareReferralRow,
    CoordinationCommandRow,
    DestinationConfirmationRow,
    EpisodeEventRow,
    MaintenanceLeaseRow,
    OutboxMessageRow,
    PermissionGrantRow,
    TransferPacketRow,
    TriageRow,
)
from careline.ports.errors import ConcurrentWriteError, IdempotencyConflictError
from careline.schemas.callback import CallbackRequest, CallbackStatus
from careline.schemas.episode import CareEpisode, Triage
from careline.schemas.events import EpisodeEventDraft
from careline.schemas.outbox import OutboxMessage, OutboxMessageDraft, OutboxStatus
from careline.schemas.profile import CareLineProfile
from careline.schemas.referral import (
    AcceptedDestination,
    AcceptedDestinationStatus,
    DestinationConfirmation,
    Referral,
)
from careline.schemas.transfer import TransferPacket


class SQLAlchemyCoordinationRepository:
    """Implement CareLine's storage operations and transaction boundaries with SQLAlchemy."""

    def __init__(
        self,
        database_url: str,
        *,
        auto_create_schema: bool,
        pool_size: int,
        max_overflow: int,
        pool_timeout: float,
        connect_timeout_seconds: float,
        on_outbox_enqueued: Callable[[], Awaitable[None]] | None,
    ) -> None:
        """Configure the repository with its database, clock, and optional jobs signal.

        Args:
            database_url: SQLAlchemy async URL
            auto_create_schema: Create the tables on start (local development);
                otherwise only check that the migrated schema is there
            pool_size: Connections kept open
            max_overflow: Extra connections allowed under load
            pool_timeout: Seconds to wait for a free connection
            connect_timeout_seconds: Seconds to wait when opening a Postgres connection
            on_outbox_enqueued: Wakes the jobs process once a text is queued, or None
        """

        self._database = Database.connect(
            database_url,
            pool_size=pool_size,
            max_overflow=max_overflow,
            pool_timeout=pool_timeout,
            connect_timeout_seconds=connect_timeout_seconds,
        )
        self._engine = self._database.engine
        self._sessions = self._database.sessions
        self._auto_create_schema = auto_create_schema
        self._on_outbox_enqueued = on_outbox_enqueued

    async def initialize(self) -> None:
        """Create tables for local use or verify access to the migration-managed database."""

        async with self._engine.begin() as connection:
            if self._auto_create_schema:
                await connection.run_sync(Base.metadata.create_all)
                return
            await connection.execute(select(CareEpisodeRow.episode_id).limit(1))

    async def close(self) -> None:
        """Dispose of the shared database engine."""

        await self._database.close()

    async def save_episode(
        self, episode: CareEpisode, event: EpisodeEventDraft | None = None
    ) -> CareEpisode:
        """Commit the episode snapshot and its event as one operation, guarded by its revision.

        Args:
            episode: The episode to save
            event: The audit event recording the change, if any
        """

        try:
            async with self._sessions.begin() as session:
                saved = await self._save_episode(session, episode)
                if event is not None:
                    await self._append_event(session, event)
        except IntegrityError as error:
            raise ConcurrentWriteError("care episode already exists") from error
        return saved

    async def _save_episode(self, session: AsyncSession, episode: CareEpisode) -> CareEpisode:
        """Write the snapshot through the active transaction and return the updated revision.

        Args:
            session: The open transaction
            episode: The episode to save; revision 0 means it is new
        """

        next_revision = episode.revision + 1
        if episode.revision == 0:
            session.add(
                CareEpisodeRow(
                    episode_id=episode.episode_id,
                    call_session_id=episode.call_session_id,
                    revision=next_revision,
                    state=episode_state(episode),
                )
            )
        else:
            result = await session.execute(
                update(CareEpisodeRow)
                .where(
                    CareEpisodeRow.episode_id == episode.episode_id,
                    CareEpisodeRow.revision == episode.revision,
                )
                .values(
                    call_session_id=episode.call_session_id,
                    revision=next_revision,
                    state=episode_state(episode),
                )
            )
            if result.rowcount != 1:  # type: ignore[attr-defined]
                raise ConcurrentWriteError("care episode revision is stale")
        # Replace the small set of permission rows within the episode transaction on each save.
        await session.execute(
            delete(PermissionGrantRow).where(PermissionGrantRow.episode_id == episode.episode_id)
        )
        for purpose, grant in episode.permissions.grants.items():
            session.add(
                PermissionGrantRow(
                    episode_id=episode.episode_id,
                    purpose=purpose.value,
                    decision=grant.decision.value,
                    decided_at=grant.decided_at,
                    event_id=grant.event_id,
                )
            )
        return episode.model_copy(update={"revision": next_revision})

    async def add_triage(self, episode_id: str, triage: Triage) -> None:
        """Persist an assessment in the episode's triage history.

        Args:
            episode_id: The ID of the episode
            triage: The new triage
        """

        async with self._sessions.begin() as session:
            session.add(
                TriageRow(
                    episode_id=episode_id,
                    urgent=triage.urgent,
                    urgent_probability=triage.urgent_probability,
                    unclear_probability=triage.unclear_probability,
                    assessed_at=triage.assessed_at,
                )
            )

    async def get_episode(self, episode_id: str) -> CareEpisode:
        """Load the episode snapshot, its permission grants, and the latest triage.

        Args:
            episode_id: The ID of the episode
        """

        async with self._sessions() as session:
            row = await session.get(CareEpisodeRow, episode_id)
            if row is None:
                raise LookupError(f"care episode {episode_id!r} does not exist")
            permission_rows = list(
                (
                    await session.scalars(
                        select(PermissionGrantRow).where(
                            PermissionGrantRow.episode_id == episode_id
                        )
                    )
                ).all()
            )
            triage_row = await session.scalar(
                select(TriageRow)
                .where(TriageRow.episode_id == episode_id)
                .order_by(TriageRow.triage_id.desc())
                .limit(1)
            )
        triage = None
        if triage_row is not None:
            triage = triage_from_row(triage_row)
        return episode_from_state(
            episode_id, row.revision, row.state, permissions_from_rows(permission_rows), triage
        )

    async def append_episode_event(self, event: EpisodeEventDraft) -> None:
        """Commit a standalone event to the episode's timeline.

        Args:
            event: The event to add
        """

        async with self._sessions.begin() as session:
            await self._append_event(session, event)

    async def _append_event(self, session: AsyncSession, event: EpisodeEventDraft) -> None:
        """Assign the next event sequence and write the event in the current transaction.

        Args:
            session: The open transaction
            event: The event to add
        """

        # Two concurrent writers can read the same next sequence. The unique constraint
        # on episode and sequence rejects the second insert and prevents duplicate ordering.
        last_sequence = await session.scalar(
            select(func.max(EpisodeEventRow.sequence)).where(
                EpisodeEventRow.episode_id == event.episode_id
            )
        )
        sequence = 1
        if last_sequence is not None:
            sequence = last_sequence + 1
        session.add(
            EpisodeEventRow(
                event_id=event.event_id,
                episode_id=event.episode_id,
                sequence=sequence,
                event_type=event.event_type.value,
                actor_type=event.actor.actor_type.value,
                actor_id=event.actor.actor_id,
                payload=dict(event.payload),
                occurred_at=event.occurred_at,
                command_id=event.command_id,
            )
        )

    async def commit_profile(
        self, profile: CareLineProfile, phone_lookup_key: str, event: EpisodeEventDraft
    ) -> None:
        """Commit the profile, hashed number lookup, and audit event in the same transaction.

        A number already saved to someone else stays theirs: on a shared phone
        the first person to save it is the one CareLine asks about.

        Args:
            profile: The caller's profile
            phone_lookup_key: The caller's hashed phone number
            event: The episode event recording the save
        """

        async with self._sessions.begin() as session:
            await session.merge(
                CareProfileRow(
                    careline_user_id=profile.careline_user_id,
                    display_name=profile.display_name,
                    contacts=profile_contacts(profile),
                )
            )
            saved_number = await session.get(CallerNumberRow, phone_lookup_key)
            if saved_number is None:
                session.add(
                    CallerNumberRow(
                        phone_lookup_key=phone_lookup_key,
                        careline_user_id=profile.careline_user_id,
                    )
                )
            await self._append_event(session, event)

    async def find_profile_by_phone(self, phone_lookup_key: str) -> CareLineProfile | None:
        """Resolve the caller profile indexed by a hashed phone number.

        Args:
            phone_lookup_key: The caller's hashed phone number
        """

        async with self._sessions() as session:
            number = await session.get(CallerNumberRow, phone_lookup_key)
            if number is None:
                return None
        return await self.get_profile(number.careline_user_id)

    async def get_profile(self, careline_user_id: str) -> CareLineProfile | None:
        """Retrieve a saved caller profile by its ID.

        Args:
            careline_user_id: The caller's CareLine user id
        """

        async with self._sessions() as session:
            row = await session.get(CareProfileRow, careline_user_id)
            if row is None:
                return None
            return profile_from_row(row.careline_user_id, row.display_name, row.contacts)

    async def enqueue_outbox_message(self, draft: OutboxMessageDraft) -> OutboxMessage:
        """Commit the SMS outbox record before signaling that delivery work is ready.

        Args:
            draft: The text to queue
        """

        row = self._outbox_row(draft)
        async with self._sessions.begin() as session:
            session.add(row)
        if self._on_outbox_enqueued is not None:
            await self._on_outbox_enqueued()
        return self._outbox_message_from_row(row)

    async def get_outbox_message(self, message_id: str) -> OutboxMessage | None:
        """Read the queued message by ID when it exists.

        Args:
            message_id: The text's id
        """

        async with self._sessions() as session:
            row = await session.get(OutboxMessageRow, message_id)
            if row is None:
                return None
            return self._outbox_message_from_row(row)

    async def list_due_outbox_messages(self, now: datetime, *, limit: int) -> list[OutboxMessage]:
        """Find the messages ready for delivery, including those with expired delivery leases.

        Args:
            now: The current time
            limit: Most texts returned
        """

        async with self._sessions() as session:
            rows = await session.scalars(
                select(OutboxMessageRow)
                .where(
                    or_(
                        and_(
                            OutboxMessageRow.status == OutboxStatus.PENDING.value,
                            OutboxMessageRow.available_at <= now,
                        ),
                        and_(
                            OutboxMessageRow.status == OutboxStatus.DELIVERING.value,
                            OutboxMessageRow.lease_expires_at < now,
                        ),
                    )
                )
                .order_by(OutboxMessageRow.available_at)
                .limit(limit)
            )
            messages: list[OutboxMessage] = []
            for row in rows:
                messages.append(self._outbox_message_from_row(row))
            return messages

    async def claim_outbox_message(
        self, message_id: str, owner: str, now: datetime, lease_until: datetime
    ) -> OutboxMessage | None:
        """Grant a delivery lease when the message is due and has no unexpired claim.

        Args:
            message_id: The text to claim
            owner: The worker claiming it
            now: The current time
            lease_until: When the claim runs out
        """

        async with self._sessions.begin() as session:
            row = await session.scalar(
                update(OutboxMessageRow)
                .where(
                    OutboxMessageRow.message_id == message_id,
                    or_(
                        and_(
                            OutboxMessageRow.status == OutboxStatus.PENDING.value,
                            OutboxMessageRow.available_at <= now,
                        ),
                        and_(
                            OutboxMessageRow.status == OutboxStatus.DELIVERING.value,
                            OutboxMessageRow.lease_expires_at < now,
                        ),
                    ),
                )
                .values(
                    status=OutboxStatus.DELIVERING.value,
                    lease_owner=owner,
                    lease_expires_at=lease_until,
                    updated_at=now,
                )
                .returning(OutboxMessageRow)
            )
            if row is None:
                return None
            return self._outbox_message_from_row(row)

    async def acknowledge_outbox_message(
        self, message_id: str, owner: str, now: datetime
    ) -> OutboxMessage | None:
        """Mark the leased message delivered after the provider accepts the request.

        Args:
            message_id: The text that was sent
            owner: The worker that sent it
            now: The current time
        """

        async with self._sessions.begin() as session:
            row = await session.scalar(
                update(OutboxMessageRow)
                .where(
                    OutboxMessageRow.message_id == message_id,
                    OutboxMessageRow.lease_owner == owner,
                    OutboxMessageRow.status == OutboxStatus.DELIVERING.value,
                )
                .values(
                    status=OutboxStatus.DELIVERED.value,
                    lease_owner=None,
                    lease_expires_at=None,
                    last_error_type=None,
                    updated_at=now,
                )
                .returning(OutboxMessageRow)
            )
            if row is None:
                return None
            return self._outbox_message_from_row(row)

    async def retry_outbox_message(
        self, message_id: str, owner: str, now: datetime, available_at: datetime, error_type: str
    ) -> OutboxMessage | None:
        """Release the delivery claim and move the next attempt to a later time.

        Args:
            message_id: The text that failed
            owner: The worker that tried it
            now: The current time
            available_at: When it may be tried again
            error_type: Why it failed
        """

        async with self._sessions.begin() as session:
            row = await session.scalar(
                update(OutboxMessageRow)
                .where(
                    OutboxMessageRow.message_id == message_id,
                    OutboxMessageRow.lease_owner == owner,
                    OutboxMessageRow.status == OutboxStatus.DELIVERING.value,
                )
                .values(
                    status=OutboxStatus.PENDING.value,
                    attempts=OutboxMessageRow.attempts + 1,
                    available_at=available_at,
                    lease_owner=None,
                    lease_expires_at=None,
                    last_error_type=error_type,
                    updated_at=now,
                )
                .returning(OutboxMessageRow)
            )
            if row is None:
                return None
            return self._outbox_message_from_row(row)

    async def dead_letter_outbox_message(
        self, message_id: str, owner: str, now: datetime, error_type: str
    ) -> OutboxMessage | None:
        """Finish a failed message in the dead letter state for later review.

        Args:
            message_id: The text that failed
            owner: The worker that tried it
            now: The current time
            error_type: Why it last failed
        """

        async with self._sessions.begin() as session:
            row = await session.scalar(
                update(OutboxMessageRow)
                .where(
                    OutboxMessageRow.message_id == message_id,
                    OutboxMessageRow.lease_owner == owner,
                    OutboxMessageRow.status == OutboxStatus.DELIVERING.value,
                )
                .values(
                    status=OutboxStatus.DEAD_LETTER.value,
                    attempts=OutboxMessageRow.attempts + 1,
                    lease_owner=None,
                    lease_expires_at=None,
                    last_error_type=error_type,
                    updated_at=now,
                )
                .returning(OutboxMessageRow)
            )
            if row is None:
                return None
            return self._outbox_message_from_row(row)

    async def purge_finished_outbox(self, cutoff: datetime, *, limit: int) -> int:
        """Remove delivered or dead letter rows whose last update predates the retention cutoff.

        They hold the caller's phone number, so none is kept longer than this.

        Args:
            cutoff: Texts last updated before this are deleted
            limit: Most texts deleted in one pass
        """

        async with self._sessions.begin() as session:
            message_ids = list(
                (
                    await session.scalars(
                        select(OutboxMessageRow.message_id)
                        .where(
                            OutboxMessageRow.status.in_(
                                (OutboxStatus.DELIVERED.value, OutboxStatus.DEAD_LETTER.value)
                            ),
                            OutboxMessageRow.updated_at < cutoff,
                        )
                        .order_by(OutboxMessageRow.updated_at)
                        .limit(limit)
                    )
                ).all()
            )
            if not message_ids:
                return 0
            result = await session.execute(
                delete(OutboxMessageRow).where(OutboxMessageRow.message_id.in_(message_ids))
            )
            return result.rowcount  # type: ignore[attr-defined,no-any-return]

    async def claim_maintenance_lease(
        self,
        lease_name: str,
        owner: str,
        now: datetime,
        lease_until: datetime,
    ) -> bool:
        """Acquire the job lease when it is available to this worker.

        An expired lease, or one this owner already holds, is taken over by
        one conditional update. A lease that does not exist yet is inserted;
        if two processes insert at once, the second gets False.

        Args:
            lease_name: The job's name
            owner: The process claiming it
            now: The current time
            lease_until: When the claim runs out
        """

        try:
            async with self._sessions.begin() as session:
                result = await session.execute(
                    update(MaintenanceLeaseRow)
                    .where(
                        MaintenanceLeaseRow.lease_name == lease_name,
                        or_(
                            MaintenanceLeaseRow.lease_expires_at < now,
                            MaintenanceLeaseRow.lease_owner == owner,
                        ),
                    )
                    .values(
                        lease_owner=owner,
                        lease_expires_at=lease_until,
                        updated_at=now,
                    )
                )
                if result.rowcount == 1:  # type: ignore[attr-defined]
                    return True
                session.add(
                    MaintenanceLeaseRow(
                        lease_name=lease_name,
                        lease_owner=owner,
                        lease_expires_at=lease_until,
                        updated_at=now,
                    )
                )
                await session.flush()
        except IntegrityError:
            return False
        return True

    @staticmethod
    def _outbox_row(draft: OutboxMessageDraft) -> OutboxMessageRow:
        """Turn a pending SMS draft into the row that will be inserted in the outbox.

        Args:
            draft: The text to queue
        """

        return OutboxMessageRow(
            message_id=draft.message_id,
            episode_id=draft.episode_id,
            destination=draft.destination,
            body=draft.body,
            status=OutboxStatus.PENDING.value,
            attempts=0,
            max_attempts=draft.max_attempts,
            available_at=draft.available_at,
            created_at=draft.created_at,
            updated_at=draft.created_at,
        )

    @staticmethod
    def _outbox_message_from_row(row: OutboxMessageRow) -> OutboxMessage:
        """Return the application message represented by the outbox row.

        Args:
            row: The text's row
        """

        lease_expires_at = None
        if row.lease_expires_at is not None:
            lease_expires_at = as_utc(row.lease_expires_at)
        return OutboxMessage(
            message_id=row.message_id,
            episode_id=row.episode_id,
            destination=row.destination,
            body=row.body,
            status=OutboxStatus(row.status),
            attempts=row.attempts,
            max_attempts=row.max_attempts,
            available_at=as_utc(row.available_at),
            created_at=as_utc(row.created_at),
            updated_at=as_utc(row.updated_at),
            lease_owner=row.lease_owner,
            lease_expires_at=lease_expires_at,
            last_error_type=row.last_error_type,
        )

    async def get_accepted_destination(self, accepted_destination_id: str) -> AcceptedDestination:
        """Retrieve the saved destination choice by its ID.

        Args:
            accepted_destination_id: The choice's id
        """

        async with self._sessions() as session:
            row = await session.get(AcceptedDestinationRow, accepted_destination_id)
            if row is None:
                raise LookupError(f"destination {accepted_destination_id!r} does not exist")
            return self._destination_from_row(row)

    async def list_chosen_facility_ids(self, episode_id: str) -> list[str]:
        """Read the caller's destination history in the order the choices were made.

        Args:
            episode_id: The caller's episode
        """

        async with self._sessions() as session:
            facility_ids = await session.scalars(
                select(DestinationConfirmationRow.facility_id)
                .where(DestinationConfirmationRow.episode_id == episode_id)
                .order_by(DestinationConfirmationRow.created_at)
            )
            return list(facility_ids)

    @staticmethod
    def _destination_from_row(row: AcceptedDestinationRow) -> AcceptedDestination:
        """Reconstruct the application destination record from its persisted fields.

        Args:
            row: The choice's row
        """

        updated_at = None
        if row.updated_at is not None:
            updated_at = as_utc(row.updated_at)
        return AcceptedDestination(
            accepted_destination_id=row.accepted_destination_id,
            facility_id=row.facility_id,
            accepted_at=as_utc(row.accepted_at),
            status=AcceptedDestinationStatus(row.status),
            updated_at=updated_at,
        )

    async def commit_acceptance(
        self,
        episode: CareEpisode,
        destination: AcceptedDestination,
        superseded_destination_id: str | None,
        confirmation: DestinationConfirmation,
        events: tuple[EpisodeEventDraft, ...],
    ) -> None:
        """Commit the chosen destination and accompanying events together.

        Args:
            episode: The episode pointing at the new choice
            destination: The facility the caller chose
            superseded_destination_id: The previous choice, now superseded, if any
            confirmation: The record of the caller's choice
            events: The episode events recording the choice
        """

        async with self._sessions.begin() as session:
            session.add(
                DestinationConfirmationRow(
                    confirmation_id=confirmation.confirmation_id,
                    episode_id=confirmation.episode_id,
                    facility_id=confirmation.facility_id,
                    actor_id=confirmation.actor_id,
                    source_turn_id=confirmation.source_turn_id,
                    created_at=confirmation.created_at,
                )
            )
            if superseded_destination_id is not None:
                await session.execute(
                    update(AcceptedDestinationRow)
                    .where(
                        AcceptedDestinationRow.accepted_destination_id == superseded_destination_id
                    )
                    .values(
                        status=AcceptedDestinationStatus.SUPERSEDED.value,
                        updated_at=confirmation.created_at,
                    )
                )
            await self._save_episode(session, episode)
            session.add(
                AcceptedDestinationRow(
                    accepted_destination_id=destination.accepted_destination_id,
                    facility_id=destination.facility_id,
                    accepted_at=destination.accepted_at,
                    status=destination.status.value,
                    updated_at=destination.updated_at,
                )
            )
            for event in events:
                await self._append_event(session, event)

    async def commit_handoff(
        self,
        episode: CareEpisode,
        referral: Referral,
        packet: TransferPacket,
        events: tuple[EpisodeEventDraft, ...],
    ) -> None:
        """Commit the handoff's referral, transfer packet, and audit events together.

        Args:
            episode: The episode pointing at the referral
            referral: The record that the caller's details were shared
            packet: What the facility was told
            events: The episode events recording the handoff
        """

        async with self._sessions.begin() as session:
            await self._save_episode(session, episode)
            session.add(
                CareReferralRow(
                    referral_id=referral.referral_id,
                    episode_id=referral.episode_id,
                    accepted_destination_id=referral.destination.accepted_destination_id,
                    status=referral.status.value,
                    created_at=referral.created_at,
                    updated_at=referral.updated_at,
                )
            )
            session.add(
                TransferPacketRow(
                    packet_id=packet.packet_id,
                    episode_id=packet.episode_id,
                    referral_id=packet.referral_id,
                    accepted_destination_id=packet.accepted_destination_id,
                    shared_details=packet.shared_details,
                    created_at=packet.created_at,
                )
            )
            for event in events:
                await self._append_event(session, event)

    @staticmethod
    def _callback_request_from_row(row: CallbackRequestRow) -> CallbackRequest:
        """Convert a persisted callback row into the record used by the service.

        Args:
            row: The request's row
        """

        return CallbackRequest(
            request_id=row.request_id,
            episode_id=row.episode_id,
            permission_event_id=row.permission_event_id,
            status=CallbackStatus(row.status),
            dial_count=row.dial_count,
            room_name=row.room_name,
            created_at=as_utc(row.created_at),
            updated_at=as_utc(row.updated_at),
        )

    async def create_callback_request(
        self, request: CallbackRequest, event: EpisodeEventDraft, idempotency_key: str
    ) -> None:
        """Insert the callback request, opening event, and command key in one transaction.

        Args:
            request: The new callback request
            event: The episode event recording the request
            idempotency_key: The key the same request is found by again
        """

        async with self._sessions.begin() as session:
            session.add(
                CallbackRequestRow(
                    request_id=request.request_id,
                    episode_id=request.episode_id,
                    permission_event_id=request.permission_event_id,
                    status=request.status.value,
                    dial_count=request.dial_count,
                    room_name=request.room_name,
                    created_at=request.created_at,
                    updated_at=request.updated_at,
                )
            )
            await self._append_event(session, event)
            session.add(
                CoordinationCommandRow(
                    idempotency_key=idempotency_key,
                    episode_id=request.episode_id,
                    resource_id=request.request_id,
                    created_at=request.created_at,
                )
            )

    async def get_callback_request(self, request_id: str) -> CallbackRequest | None:
        """Retrieve the callback request associated with this ID.

        Args:
            request_id: The callback request's id
        """

        async with self._sessions() as session:
            row = await session.get(CallbackRequestRow, request_id)
            if row is None:
                return None
            return self._callback_request_from_row(row)

    async def get_callback_request_for_command(
        self, episode_id: str, idempotency_key: str
    ) -> CallbackRequest | None:
        """Look up the callback that was previously created for an idempotency key.

        Args:
            episode_id: The caller's episode
            idempotency_key: The key the request was made with

        Raises:
            IdempotencyConflictError: If the key was used on another episode
        """

        async with self._sessions() as session:
            command = await session.get(CoordinationCommandRow, idempotency_key)
            if command is None:
                return None
            if command.episode_id != episode_id:
                raise IdempotencyConflictError("idempotency key belongs to another episode")
            row = await session.get(CallbackRequestRow, command.resource_id)
            assert row is not None
            return self._callback_request_from_row(row)

    async def list_episode_callback_requests(self, episode_id: str) -> list[CallbackRequest]:
        """Load the episode's callback requests from oldest to newest.

        Args:
            episode_id: The caller's episode
        """

        async with self._sessions() as session:
            rows = await session.scalars(
                select(CallbackRequestRow)
                .where(CallbackRequestRow.episode_id == episode_id)
                .order_by(CallbackRequestRow.created_at)
            )
            requests: list[CallbackRequest] = []
            for row in rows:
                requests.append(self._callback_request_from_row(row))
            return requests

    async def save_callback_progress(
        self, previous: CallbackRequest, updated: CallbackRequest, event: EpisodeEventDraft
    ) -> None:
        """Commit the updated callback status, dial count, and room alongside the event.

        The update matches the request's previous status in SQL. When another
        worker has already moved it, the stale update fails before its caller
        can place the dial.

        Args:
            previous: The callback as it was read
            updated: The callback with its changes
            event: The episode event recording the change

        Raises:
            ConcurrentWriteError: If the callback's status changed since it was read
        """

        async with self._sessions.begin() as session:
            result = await session.execute(
                update(CallbackRequestRow)
                .where(
                    CallbackRequestRow.request_id == updated.request_id,
                    CallbackRequestRow.status == previous.status.value,
                )
                .values(
                    status=updated.status.value,
                    dial_count=updated.dial_count,
                    room_name=updated.room_name,
                    updated_at=updated.updated_at,
                )
            )
            if result.rowcount != 1:  # type: ignore[attr-defined]
                raise ConcurrentWriteError("callback status changed concurrently")
            await self._append_event(session, event)

    async def list_callback_requests_by_status(
        self, status: CallbackStatus, *, limit: int
    ) -> list[CallbackRequest]:
        """Read the oldest callback requests in the supplied status.

        Args:
            status: The status to look for
            limit: Most requests returned
        """

        async with self._sessions() as session:
            rows = list(
                (
                    await session.scalars(
                        select(CallbackRequestRow)
                        .where(CallbackRequestRow.status == status.value)
                        .order_by(CallbackRequestRow.created_at)
                        .limit(limit)
                    )
                ).all()
            )
            return [self._callback_request_from_row(row) for row in rows]

    async def list_callbacks_to_retry(
        self, last_dialled_before: datetime, max_dials: int, *, limit: int
    ) -> list[CallbackRequest]:
        """Find unanswered or failed callbacks whose next attempt is due.

        Args:
            last_dialled_before: Only callbacks whose last dial ended before this
            max_dials: Callbacks dialled this many times are not tried again
            limit: Most callbacks returned
        """

        retryable = [CallbackStatus.NO_ANSWER.value, CallbackStatus.FAILED.value]
        async with self._sessions() as session:
            rows = await session.scalars(
                select(CallbackRequestRow)
                .where(
                    CallbackRequestRow.status.in_(retryable),
                    CallbackRequestRow.dial_count < max_dials,
                    CallbackRequestRow.updated_at < last_dialled_before,
                )
                .order_by(CallbackRequestRow.updated_at)
                .limit(limit)
            )
            requests: list[CallbackRequest] = []
            for row in rows:
                requests.append(self._callback_request_from_row(row))
            return requests
