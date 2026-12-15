"""pr_pool_items 用户低摩擦反馈池。

Revision ID: 20261208_0006
Revises: 20261207_0005
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261208_0006"
down_revision: str | None = "20261207_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "pr_pool_items",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("task_id", sa.String(36), nullable=False),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("candidate_pattern_id", sa.String(36), nullable=True),
        sa.Column("match_level", sa.String(32), nullable=True),
        sa.Column("user_label", sa.String(32), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("reviewed_by", sa.String(36), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_pr_pool_items"),
        sa.CheckConstraint("status IN ('pending','accepted','rejected')", name="ck_pr_pool_items_status"),
        sa.ForeignKeyConstraint(["task_id"], ["recognition_tasks.id"], name="fk_pr_pool_items_task_id"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_pr_pool_items_user_id"),
        sa.ForeignKeyConstraint(["candidate_pattern_id"], ["patterns.id"], name="fk_pr_pool_items_candidate"),
        sa.ForeignKeyConstraint(["reviewed_by"], ["users.id"], name="fk_pr_pool_items_reviewed_by"),
    )
    op.create_index("ix_pr_pool_items_status_created", "pr_pool_items", ["status", "created_at"])
    op.create_index("ix_pr_pool_items_task", "pr_pool_items", ["task_id"])


def downgrade() -> None:
    op.drop_index("ix_pr_pool_items_task", table_name="pr_pool_items")
    op.drop_index("ix_pr_pool_items_status_created", table_name="pr_pool_items")
    op.drop_table("pr_pool_items")