"""poll and event triggers

Revision ID: 7c1e9b2a4d10
Revises: 2249f42a1d33
Create Date: 2026-12-27 12:40:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "7c1e9b2a4d10"
down_revision: Union[str, None] = "2249f42a1d33"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "poll_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("node_key", sa.String(length=80), nullable=False),
        sa.Column("url", sa.String(length=500), nullable=False),
        sa.Column("interval_seconds", sa.Integer(), nullable=False),
        sa.Column("items_path", sa.String(length=120), nullable=False),
        sa.Column("id_field", sa.String(length=80), nullable=False),
        sa.Column("cursor", sa.JSON(), nullable=False),
        sa.Column("next_poll_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_poll_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["workflow_id"], ["workflows.id"]),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_poll_jobs_workspace_id", "poll_jobs", ["workspace_id"])
    op.create_index("ix_poll_jobs_workflow_id", "poll_jobs", ["workflow_id"])
    op.create_index("ix_poll_jobs_next_poll_at", "poll_jobs", ["next_poll_at"])

    op.create_table(
        "event_registrations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("path_token", sa.String(length=80), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["workflow_id"], ["workflows.id"]),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_event_registrations_workspace_id", "event_registrations", ["workspace_id"])
    op.create_index("ix_event_registrations_workflow_id", "event_registrations", ["workflow_id"])
    op.create_index("ix_event_registrations_path_token", "event_registrations", ["path_token"], unique=True)

    op.create_table(
        "event_records",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("registration_id", sa.Uuid(), nullable=False),
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("execution_id", sa.Uuid(), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["registration_id"], ["event_registrations.id"]),
        sa.ForeignKeyConstraint(["workflow_id"], ["workflows.id"]),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_event_records_workspace_id", "event_records", ["workspace_id"])
    op.create_index("ix_event_records_registration_id", "event_records", ["registration_id"])
    op.create_index("ix_event_records_workflow_id", "event_records", ["workflow_id"])
    op.create_index("ix_event_records_created_at", "event_records", ["created_at"])


def downgrade() -> None:
    op.drop_table("event_records")
    op.drop_table("event_registrations")
    op.drop_table("poll_jobs")
