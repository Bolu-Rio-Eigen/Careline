from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "1f0c2b7a9e54"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the initial database schema for episodes, coordination, and background work."""

    op.create_table(
        "accepted_destinations",
        sa.Column("accepted_destination_id", sa.String(length=48), nullable=False),
        sa.Column("facility_id", sa.String(length=48), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("accepted_destination_id"),
    )
    op.create_index(
        "ix_accepted_destinations_facility_id", "accepted_destinations", ["facility_id"]
    )

    op.create_table(
        "care_episodes",
        sa.Column("episode_id", sa.String(length=48), nullable=False),
        sa.Column("call_session_id", sa.String(length=64), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("state", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("episode_id"),
    )
    op.create_index("ix_care_episodes_call_session_id", "care_episodes", ["call_session_id"])

    op.create_table(
        "careline_profiles",
        sa.Column("careline_user_id", sa.String(length=48), nullable=False),
        sa.Column("display_name", sa.String(length=160), nullable=True),
        sa.Column("contacts", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("careline_user_id"),
    )

    op.create_table(
        "maintenance_leases",
        sa.Column("lease_name", sa.String(length=80), nullable=False),
        sa.Column("lease_owner", sa.String(length=160), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("lease_name"),
    )

    op.create_table(
        "outbox_messages",
        sa.Column("message_id", sa.String(length=48), nullable=False),
        sa.Column("episode_id", sa.String(length=48), nullable=False),
        sa.Column("destination", sa.String(length=20), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_owner", sa.String(length=160), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_type", sa.String(length=120), nullable=True),
        sa.ForeignKeyConstraint(["episode_id"], ["care_episodes.episode_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("message_id"),
    )
    op.create_index("ix_outbox_messages_episode_id", "outbox_messages", ["episode_id"])
    op.create_index("ix_outbox_messages_due", "outbox_messages", ["status", "available_at"])

    op.create_table(
        "callback_requests",
        sa.Column("request_id", sa.String(length=48), nullable=False),
        sa.Column("episode_id", sa.String(length=48), nullable=False),
        sa.Column("permission_event_id", sa.String(length=48), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("dial_count", sa.Integer(), nullable=False),
        sa.Column("room_name", sa.String(length=160), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["episode_id"], ["care_episodes.episode_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("request_id"),
    )
    op.create_index("ix_callback_requests_episode_id", "callback_requests", ["episode_id"])

    op.create_table(
        "caller_numbers",
        sa.Column("phone_lookup_key", sa.String(length=160), nullable=False),
        sa.Column("careline_user_id", sa.String(length=48), nullable=False),
        sa.ForeignKeyConstraint(
            ["careline_user_id"], ["careline_profiles.careline_user_id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("phone_lookup_key"),
    )
    op.create_index("ix_caller_numbers_careline_user_id", "caller_numbers", ["careline_user_id"])

    op.create_table(
        "care_referrals",
        sa.Column("referral_id", sa.String(length=48), nullable=False),
        sa.Column("episode_id", sa.String(length=48), nullable=False),
        sa.Column("accepted_destination_id", sa.String(length=48), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["accepted_destination_id"], ["accepted_destinations.accepted_destination_id"]
        ),
        sa.ForeignKeyConstraint(["episode_id"], ["care_episodes.episode_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("referral_id"),
    )
    op.create_index("ix_care_referrals_episode_id", "care_referrals", ["episode_id"])

    op.create_table(
        "coordination_commands",
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("episode_id", sa.String(length=48), nullable=False),
        sa.Column("resource_id", sa.String(length=48), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["episode_id"], ["care_episodes.episode_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("idempotency_key"),
    )
    op.create_index("ix_coordination_commands_episode_id", "coordination_commands", ["episode_id"])

    op.create_table(
        "destination_confirmations",
        sa.Column("confirmation_id", sa.String(length=48), nullable=False),
        sa.Column("episode_id", sa.String(length=48), nullable=False),
        sa.Column("facility_id", sa.String(length=48), nullable=False),
        sa.Column("actor_id", sa.String(length=160), nullable=False),
        sa.Column("source_turn_id", sa.String(length=80), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["episode_id"], ["care_episodes.episode_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("confirmation_id"),
    )
    op.create_index(
        "ix_destination_confirmations_episode_id", "destination_confirmations", ["episode_id"]
    )
    op.create_index(
        "ix_destination_confirmations_facility_id", "destination_confirmations", ["facility_id"]
    )

    op.create_table(
        "episode_events",
        sa.Column("event_id", sa.String(length=48), nullable=False),
        sa.Column("episode_id", sa.String(length=48), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=48), nullable=False),
        sa.Column("actor_type", sa.String(length=24), nullable=False),
        sa.Column("actor_id", sa.String(length=160), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("command_id", sa.String(length=160), nullable=True),
        sa.ForeignKeyConstraint(["episode_id"], ["care_episodes.episode_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("event_id"),
        sa.UniqueConstraint("episode_id", "sequence", name="uq_episode_event_sequence"),
    )
    op.create_index("ix_episode_events_timeline", "episode_events", ["episode_id", "sequence"])

    op.create_table(
        "episode_triage",
        sa.Column("triage_id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("episode_id", sa.String(length=48), nullable=False),
        sa.Column("urgent", sa.Boolean(), nullable=False),
        sa.Column("urgent_probability", sa.Float(), nullable=False),
        sa.Column("unclear_probability", sa.Float(), nullable=False),
        sa.Column("assessed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["episode_id"], ["care_episodes.episode_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("triage_id"),
    )
    op.create_index("ix_episode_triage_episode_id", "episode_triage", ["episode_id"])

    op.create_table(
        "episode_permissions",
        sa.Column("episode_id", sa.String(length=48), nullable=False),
        sa.Column("purpose", sa.String(length=40), nullable=False),
        sa.Column("decision", sa.String(length=16), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("event_id", sa.String(length=48), nullable=False),
        sa.ForeignKeyConstraint(["episode_id"], ["care_episodes.episode_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("episode_id", "purpose"),
    )

    op.create_table(
        "transfer_packets",
        sa.Column("packet_id", sa.String(length=48), nullable=False),
        sa.Column("episode_id", sa.String(length=48), nullable=False),
        sa.Column("referral_id", sa.String(length=48), nullable=False),
        sa.Column("accepted_destination_id", sa.String(length=48), nullable=False),
        sa.Column("shared_details", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["accepted_destination_id"], ["accepted_destinations.accepted_destination_id"]
        ),
        sa.ForeignKeyConstraint(["episode_id"], ["care_episodes.episode_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["referral_id"], ["care_referrals.referral_id"]),
        sa.PrimaryKeyConstraint("packet_id"),
    )
    op.create_index("ix_transfer_packets_episode_id", "transfer_packets", ["episode_id"])


def downgrade() -> None:
    """Remove the initial schema in foreign key dependency order."""

    op.drop_table("transfer_packets")
    op.drop_table("episode_permissions")
    op.drop_table("episode_triage")
    op.drop_table("episode_events")
    op.drop_table("destination_confirmations")
    op.drop_table("coordination_commands")
    op.drop_table("care_referrals")
    op.drop_table("caller_numbers")
    op.drop_table("callback_requests")
    op.drop_table("outbox_messages")
    op.drop_table("maintenance_leases")
    op.drop_table("careline_profiles")
    op.drop_table("care_episodes")
    op.drop_table("accepted_destinations")
