"""花砖库登记表：系列 / 款 / 配色 / 实例 / 元素（沿用花砖登记工具的数据库设计）。

Revision ID: 20261215_0008
Revises: 20261208_0007
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261215_0008"
down_revision: str | None = "20261208_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "lib_series",
        sa.Column("series_id", sa.String(32), primary_key=True),
        sa.Column("name", sa.String(128), nullable=False, server_default=""),
        sa.Column("frame_lang", sa.String(256), nullable=False, server_default=""),
        sa.Column("theme_style", sa.String(256), nullable=False, server_default=""),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "lib_pattern",
        sa.Column("pattern_id", sa.String(36), sa.ForeignKey("patterns.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("series_id", sa.String(32), sa.ForeignKey("lib_series.series_id", ondelete="SET NULL")),
        sa.Column("std_name", sa.String(128), nullable=False, server_default=""),
        sa.Column("alias_name", sa.String(256), nullable=False, server_default=""),
        sa.Column("alias_src", sa.String(256), nullable=False, server_default=""),
        sa.Column("species_candidate", sa.String(256), nullable=False, server_default=""),
        sa.Column("species_status", sa.String(32), nullable=False, server_default="未考据"),
        sa.Column("role", sa.String(16), nullable=False, server_default="unknown"),
        sa.Column("pattern_type", sa.String(16), nullable=False, server_default=""),
        sa.Column("motif_desc", sa.Text(), nullable=False, server_default=""),
        sa.Column("frame_desc", sa.Text(), nullable=False, server_default=""),
        sa.Column("symmetry_frame", sa.String(64), nullable=False, server_default=""),
        sa.Column("symmetry_motif", sa.String(64), nullable=False, server_default=""),
        sa.Column("continuous", sa.String(32), nullable=False, server_default=""),
        sa.Column("grid_equal", sa.String(32), nullable=False, server_default=""),
        sa.Column("combo_mode", sa.String(64), nullable=False, server_default=""),
        sa.Column("shape", sa.String(64), nullable=False, server_default=""),
        sa.Column("size_note", sa.String(128), nullable=False, server_default=""),
        sa.Column("elements", sa.String(512), nullable=False, server_default=""),
        sa.Column("status", sa.String(32), nullable=False, server_default="待命名"),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "lib_colorway",
        sa.Column("colorway_id", sa.String(32), primary_key=True),
        sa.Column("pattern_id", sa.String(36), sa.ForeignKey("patterns.id", ondelete="CASCADE")),
        sa.Column("name", sa.String(128), nullable=False, server_default=""),
        sa.Column("n_colors", sa.String(32), nullable=False, server_default=""),
        sa.Column("warm_cool", sa.String(32), nullable=False, server_default=""),
        sa.Column("value_order", sa.String(64), nullable=False, server_default=""),
        sa.Column("confusable_with", sa.String(256), nullable=False, server_default=""),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "lib_instance",
        sa.Column("rel_path", sa.String(1024), primary_key=True),
        sa.Column("instance_id", sa.String(64), nullable=False, server_default=""),
        sa.Column("pattern_id", sa.String(36), sa.ForeignKey("patterns.id", ondelete="SET NULL")),
        sa.Column("colorway_id", sa.String(32), sa.ForeignKey("lib_colorway.colorway_id", ondelete="SET NULL")),
        sa.Column("asset_id", sa.String(36), sa.ForeignKey("assets.id", ondelete="SET NULL")),
        sa.Column("file", sa.String(512), nullable=False, server_default=""),
        sa.Column("place", sa.String(32), nullable=False, server_default=""),
        sa.Column("place_name", sa.String(256), nullable=False, server_default=""),
        sa.Column("pos", sa.String(32), nullable=False, server_default=""),
        sa.Column("region", sa.String(32), nullable=False, server_default=""),
        sa.Column("pano", sa.String(256), nullable=False, server_default=""),
        sa.Column("material", sa.String(64), nullable=False, server_default=""),
        sa.Column("shape", sa.String(64), nullable=False, server_default=""),
        sa.Column("size_cm", sa.String(64), nullable=False, server_default=""),
        sa.Column("relief", sa.String(64), nullable=False, server_default=""),
        sa.Column("lighting", sa.String(64), nullable=False, server_default=""),
        sa.Column("usage", sa.String(128), nullable=False, server_default=""),
        sa.Column("source", sa.String(64), nullable=False, server_default=""),
        sa.Column("rights", sa.String(64), nullable=False, server_default=""),
        sa.Column("basis", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(32), nullable=False, server_default="待标注"),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "lib_element",
        sa.Column("element_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(64), nullable=False, unique=True),
        sa.Column("alias", sa.String(128), nullable=False, server_default=""),
        sa.Column("desc", sa.String(512), nullable=False, server_default=""),
        sa.Column("first_seen", sa.String(256), nullable=False, server_default=""),
    )


def downgrade() -> None:
    for table in ("lib_element", "lib_instance", "lib_colorway", "lib_pattern", "lib_series"):
        op.drop_table(table)
