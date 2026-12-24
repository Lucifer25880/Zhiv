"""Add equipment source and historical telemetry.

Revision ID: 0004
Revises: 0003
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("device", sa.Column("source", sa.String(16), nullable=False, server_default="manual"))
    op.add_column("device", sa.Column("source_ref", sa.String(255), nullable=True))
    op.create_table(
        "device_telemetry",
        sa.Column("device_id", sa.Integer(), sa.ForeignKey("device.id", ondelete="CASCADE"), nullable=False),
        sa.Column("observed_at", sa.DateTime(), nullable=False),
        sa.Column("samples", sa.Integer(), nullable=False),
        sa.Column("metrics", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("device_id", "observed_at"),
    )


def downgrade() -> None:
    op.drop_table("device_telemetry")
    op.drop_column("device", "source_ref")
    op.drop_column("device", "source")
