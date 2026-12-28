"""profiles and row-level security on the NEXUS tables

Revision ID: e7b3d2c19a40
Revises: c4e8a91b2d70
Create Date: 2026-12-28 12:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.rls import install_rls, remove_rls

revision: str = "e7b3d2c19a40"
down_revision: Union[str, None] = "c4e8a91b2d70"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "profiles",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("display_name", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    install_rls(op.get_bind())


def downgrade() -> None:
    remove_rls(op.get_bind())
    op.drop_table("profiles")
