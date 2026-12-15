"""cleaning_jobs 增加 trace_json。

Revision ID: 20261208_0007
Revises: 20261208_0006
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261208_0007"
down_revision: str | None = "20261208_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("cleaning_jobs") as batch:
        batch.add_column(sa.Column("trace_json", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("cleaning_jobs") as batch:
        batch.drop_column("trace_json")
