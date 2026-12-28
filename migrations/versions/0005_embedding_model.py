"""persist selected embedding model

Revision ID: 0005
Revises: 0004
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "model_configuration",
        sa.Column("embedding_model", sa.String(160), nullable=False, server_default="text-embedding-v4"),
    )


def downgrade() -> None:
    op.drop_column("model_configuration", "embedding_model")
