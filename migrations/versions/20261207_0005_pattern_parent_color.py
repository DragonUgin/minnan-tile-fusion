"""patterns 增加父级与颜色变体字段。

Revision ID: 20261207_0005
Revises: 20261203_0004
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261207_0005"
down_revision: str | None = "20261203_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("patterns") as batch:
        batch.add_column(sa.Column("parent_pattern_id", sa.String(36), nullable=True))
        batch.add_column(sa.Column("color_variant", sa.String(64), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("patterns") as batch:
        batch.drop_column("color_variant")
        batch.drop_column("parent_pattern_id")