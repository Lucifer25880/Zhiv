"""persist browser-specific model configuration

Revision ID: 0003
Revises: 0002
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "model_configuration",
        sa.Column("id", sa.String(64), nullable=False),
        sa.Column("api_key", sa.String(512), nullable=False),
        sa.Column("chat_model", sa.String(160), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_configuration")),
    )


def downgrade() -> None:
    op.drop_table("model_configuration")
