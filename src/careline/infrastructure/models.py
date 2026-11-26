from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Share the SQLAlchemy table metadata used by the ORM and Alembic."""


class CareEpisodeRow(Base):
    """Store the episode snapshot and its revision for optimistic concurrency checks."""

    __tablename__ = "care_episodes"

    episode_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    call_session_id: Mapped[str] = mapped_column(String(64), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    state: Mapped[dict[str, Any]] = mapped_column(JSON)


class TriageRow(Base):
    """Store each triage assessment so the episode can read the latest saved decision."""

    __tablename__ = "episode_triage"

    triage_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    episode_id: Mapped[str] = mapped_column(
        ForeignKey("care_episodes.episode_id", ondelete="CASCADE"), index=True
    )
    urgent: Mapped[bool] = mapped_column(Boolean)
    urgent_probability: Mapped[float] = mapped_column(Float)
    unclear_probability: Mapped[float] = mapped_column(Float)
    assessed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PermissionGrantRow(Base):
    """Store the latest answer for each permission purpose within an episode."""

    __tablename__ = "episode_permissions"

    episode_id: Mapped[str] = mapped_column(
        ForeignKey("care_episodes.episode_id", ondelete="CASCADE"), primary_key=True
    )
    purpose: Mapped[str] = mapped_column(String(40), primary_key=True)
    decision: Mapped[str] = mapped_column(String(16))
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    event_id: Mapped[str] = mapped_column(String(48))


class CareProfileRow(Base):
    """Store a confirmed caller's display name and saved contact points."""

    __tablename__ = "careline_profiles"

    careline_user_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    display_name: Mapped[str | None] = mapped_column(String(160))
    contacts: Mapped[list[dict[str, Any]]] = mapped_column(JSON)


class CallerNumberRow(Base):
    """Index a caller profile by the keyed hash of the incoming phone number.

    Only the HMAC-SHA-256 lookup key is stored here, never the number itself.
    """

    __tablename__ = "caller_numbers"

    phone_lookup_key: Mapped[str] = mapped_column(String(160), primary_key=True)
    careline_user_id: Mapped[str] = mapped_column(
        ForeignKey("careline_profiles.careline_user_id", ondelete="CASCADE"), index=True
    )


class AcceptedDestinationRow(Base):
    """Store each chosen facility and track whether it is still the active destination."""

    __tablename__ = "accepted_destinations"

    accepted_destination_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    facility_id: Mapped[str] = mapped_column(String(48), index=True)
    accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20))
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CareReferralRow(Base):
    """Store the referral created when the disclosure actually took place."""

    __tablename__ = "care_referrals"

    referral_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    episode_id: Mapped[str] = mapped_column(
        ForeignKey("care_episodes.episode_id", ondelete="CASCADE"), index=True
    )
    accepted_destination_id: Mapped[str] = mapped_column(
        ForeignKey("accepted_destinations.accepted_destination_id")
    )
    status: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TransferPacketRow(Base):
    """Keep the content transferred to the facility as part of that referral."""

    __tablename__ = "transfer_packets"

    packet_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    episode_id: Mapped[str] = mapped_column(
        ForeignKey("care_episodes.episode_id", ondelete="CASCADE"), index=True
    )
    referral_id: Mapped[str] = mapped_column(ForeignKey("care_referrals.referral_id"))
    accepted_destination_id: Mapped[str] = mapped_column(
        ForeignKey("accepted_destinations.accepted_destination_id")
    )
    shared_details: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CoordinationCommandRow(Base):
    """Link an idempotency key to the callback request created by that command."""

    __tablename__ = "coordination_commands"

    idempotency_key: Mapped[str] = mapped_column(String(160), primary_key=True)
    episode_id: Mapped[str] = mapped_column(
        ForeignKey("care_episodes.episode_id", ondelete="CASCADE"), index=True
    )
    resource_id: Mapped[str] = mapped_column(String(48))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class EpisodeEventRow(Base):
    """Store an episode event under its sequence number on the audit timeline."""

    __tablename__ = "episode_events"
    __table_args__ = (
        UniqueConstraint("episode_id", "sequence", name="uq_episode_event_sequence"),
        Index("ix_episode_events_timeline", "episode_id", "sequence"),
    )

    event_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    episode_id: Mapped[str] = mapped_column(
        ForeignKey("care_episodes.episode_id", ondelete="CASCADE")
    )
    sequence: Mapped[int] = mapped_column(Integer)
    event_type: Mapped[str] = mapped_column(String(48))
    actor_type: Mapped[str] = mapped_column(String(24))
    actor_id: Mapped[str] = mapped_column(String(160))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    command_id: Mapped[str | None] = mapped_column(String(160))


class OutboxMessageRow(Base):
    """Keep the recipient and delivery state for an SMS until the retention pass removes it."""

    __tablename__ = "outbox_messages"
    __table_args__ = (Index("ix_outbox_messages_due", "status", "available_at"),)

    message_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    episode_id: Mapped[str] = mapped_column(
        ForeignKey("care_episodes.episode_id", ondelete="CASCADE"), index=True
    )
    destination: Mapped[str] = mapped_column(String(20))
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20))
    attempts: Mapped[int] = mapped_column(Integer)
    max_attempts: Mapped[int] = mapped_column(Integer)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    lease_owner: Mapped[str | None] = mapped_column(String(160))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_type: Mapped[str | None] = mapped_column(String(120))


class MaintenanceLeaseRow(Base):
    """Track the owner and expiry of a shared maintenance lease."""

    __tablename__ = "maintenance_leases"

    lease_name: Mapped[str] = mapped_column(String(80), primary_key=True)
    lease_owner: Mapped[str] = mapped_column(String(160))
    lease_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DestinationConfirmationRow(Base):
    """Keep the caller's facility choices for the audit trail and routing history."""

    __tablename__ = "destination_confirmations"

    confirmation_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    episode_id: Mapped[str] = mapped_column(
        ForeignKey("care_episodes.episode_id", ondelete="CASCADE"), index=True
    )
    facility_id: Mapped[str] = mapped_column(String(48), index=True)
    actor_id: Mapped[str] = mapped_column(String(160))
    source_turn_id: Mapped[str] = mapped_column(String(80), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CallbackRequestRow(Base):
    """Track callback requests and the progress of their outbound SIP calls."""

    __tablename__ = "callback_requests"

    request_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    episode_id: Mapped[str] = mapped_column(
        ForeignKey("care_episodes.episode_id", ondelete="CASCADE"), index=True
    )
    permission_event_id: Mapped[str] = mapped_column(String(48))
    status: Mapped[str] = mapped_column(String(20))
    dial_count: Mapped[int] = mapped_column(Integer)
    room_name: Mapped[str | None] = mapped_column(String(160))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
