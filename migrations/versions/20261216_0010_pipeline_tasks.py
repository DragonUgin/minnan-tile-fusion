"""资产生产线：annotation_tasks / registration_tasks，PR 池增加 processed 状态。

Revision ID: 20261216_0010
Revises: 20261215_0009
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261216_0010"
down_revision: str | None = "20261215_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "annotation_tasks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("pr_item_id", sa.String(36), sa.ForeignKey("pr_pool_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("task_id", sa.String(36), sa.ForeignKey("recognition_tasks.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("image_id", sa.String(128), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("brick_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("exported_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_annotation_tasks_pr", "annotation_tasks", ["pr_item_id"])
    op.create_index("ix_annotation_tasks_status", "annotation_tasks", ["status"])

    op.create_table(
        "registration_tasks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("annotation_task_id", sa.String(36), sa.ForeignKey("annotation_tasks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("pr_item_id", sa.String(36), sa.ForeignKey("pr_pool_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("image_id", sa.String(128), nullable=False),
        sa.Column("brick_id", sa.String(16), nullable=False),
        sa.Column("final_image", sa.String(512), nullable=False),
        sa.Column("worth_cleaning", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("pattern_type", sa.String(8), nullable=False, server_default=""),
        sa.Column("final_shape", sa.String(16), nullable=False, server_default=""),
        sa.Column("width", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("height", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("code", sa.String(16), nullable=False, server_default=""),
        sa.Column("library_item_id", sa.String(36), sa.ForeignKey("lib_items.id", ondelete="SET NULL")),
        sa.Column("registered_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("registered_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_registration_tasks_annotation", "registration_tasks", ["annotation_task_id"])
    op.create_index("ix_registration_tasks_status", "registration_tasks", ["status"])

    # SQLite 的 CHECK 不能单独改，用 batch 重建 pr_pool_items 并放宽状态集合
    with op.batch_alter_table("pr_pool_items") as batch:
        batch.drop_constraint("ck_pr_pool_items_status", type_="check")
        batch.create_check_constraint("ck_pr_pool_items_status", "status IN ('pending','accepted','rejected','processed')")


def downgrade() -> None:
    op.drop_index("ix_registration_tasks_status", table_name="registration_tasks")
    op.drop_index("ix_registration_tasks_annotation", table_name="registration_tasks")
    op.drop_table("registration_tasks")
    op.drop_index("ix_annotation_tasks_status", table_name="annotation_tasks")
    op.drop_index("ix_annotation_tasks_pr", table_name="annotation_tasks")
    op.drop_table("annotation_tasks")
    with op.batch_alter_table("pr_pool_items") as batch:
        batch.drop_constraint("ck_pr_pool_items_status", type_="check")
        batch.create_check_constraint("ck_pr_pool_items_status", "status IN ('pending','accepted','rejected')")
