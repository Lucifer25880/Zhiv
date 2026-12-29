"""persist chat provider and independent embedding credential

Revision ID: 0006
Revises: 0005
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "model_configuration", sa.Column("provider", sa.String(24), nullable=False, server_default="bailian")
    )
    op.add_column("model_configuration", sa.Column("embedding_api_key", sa.String(512), nullable=True))


def downgrade() -> None:
    op.drop_column("model_configuration", "embedding_api_key")
    op.drop_column("model_configuration", "provider")
