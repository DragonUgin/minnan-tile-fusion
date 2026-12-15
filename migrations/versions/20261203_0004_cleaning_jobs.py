"""cleaning_jobs 清洗任务记录。

Revision ID: 20261203_0004
Revises: 20261203_0003
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261203_0004"
down_revision: str | None = "20261203_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "cleaning_jobs",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("task_id", sa.String(36), nullable=False),
        sa.Column("profile", sa.String(16), nullable=False),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("method", sa.String(32), nullable=True),
        sa.Column("input_asset_id", sa.String(36), nullable=False),
        sa.Column("output_asset_id", sa.String(36), nullable=True),
        sa.Column("quad_json", sa.JSON(), nullable=False),
        sa.Column("qc_json", sa.JSON(), nullable=False),
        sa.Column("locate_json", sa.JSON(), nullable=False),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("duration_ms", sa.BigInteger(), nullable=True),
        sa.Column("created_by", sa.String(36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_cleaning_jobs"),
        sa.CheckConstraint(
            "status IN ('pending','running','succeeded','failed','needs_review','skipped')",
            name="ck_cleaning_jobs_status",
        ),
        sa.ForeignKeyConstraint(["task_id"], ["recognition_tasks.id"], name="fk_cleaning_jobs_task_id_recognition_tasks"),
        sa.ForeignKeyConstraint(["input_asset_id"], ["assets.id"], name="fk_cleaning_jobs_input_asset_id_assets"),
        sa.ForeignKeyConstraint(["output_asset_id"], ["assets.id"], name="fk_cleaning_jobs_output_asset_id_assets"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name="fk_cleaning_jobs_created_by_users"),
    )
    op.create_index("ix_cleaning_jobs_task_created", "cleaning_jobs", ["task_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_cleaning_jobs_task_created", table_name="cleaning_jobs")
    op.drop_table("cleaning_jobs")