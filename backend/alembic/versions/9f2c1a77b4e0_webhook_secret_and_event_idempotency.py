"""webhook secret and event idempotency

Revision ID: 9f2c1a77b4e0
Revises: 7c1e9b2a4d10
Create Date: 2026-12-27 12:50:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "9f2c1a77b4e0"
down_revision: Union[str, None] = "7c1e9b2a4d10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("webhook_registrations", sa.Column("encrypted_secret", sa.LargeBinary(), nullable=True))
    op.add_column("event_records", sa.Column("idempotency_key", sa.String(length=200), nullable=True))
    op.create_index(
        "ix_event_records_registration_idempotency",
        "event_records",
        ["registration_id", "idempotency_key"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ix_event_records_registration_idempotency", table_name="event_records")
    op.drop_column("event_records", "idempotency_key")
    op.drop_column("webhook_registrations", "encrypted_secret")
