"""recognition_tasks 增加清洗子状态字段。

Revision ID: 20261203_0003
Revises: 20261121_0002
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261203_0003"
down_revision: str | None = "20261121_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("recognition_tasks") as batch:
        batch.add_column(sa.Column("clean_mode", sa.String(16), nullable=True))
        batch.add_column(sa.Column("clean_status", sa.String(16), nullable=True))
        batch.add_column(sa.Column("current_cleaning_job_id", sa.String(36), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("recognition_tasks") as batch:
        batch.drop_column("current_cleaning_job_id")
        batch.drop_column("clean_status")
        batch.drop_column("clean_mode")