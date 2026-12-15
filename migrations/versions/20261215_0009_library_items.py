"""花砖库登记表：一图一行，表头与《档号登记表》一致（档号,款,色,地,位,角,…）。

Revision ID: 20261215_0009
Revises: 20261215_0008
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261215_0009"
down_revision: str | None = "20261215_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "lib_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("code", sa.String(16), nullable=False, server_default=""),
        sa.Column("kuan", sa.String(8), nullable=False, server_default=""),
        sa.Column("se", sa.String(4), nullable=False, server_default=""),
        sa.Column("di", sa.String(8), nullable=False, server_default=""),
        sa.Column("wei", sa.String(4), nullable=False, server_default=""),
        sa.Column("jiao", sa.String(4), nullable=False, server_default=""),
        sa.Column("pattern_id", sa.String(36), sa.ForeignKey("patterns.id", ondelete="SET NULL")),
        sa.Column("filename", sa.String(512), nullable=False, server_default=""),
        sa.Column("rel_path", sa.String(1024), nullable=False, server_default=""),
        sa.Column("asset_id", sa.String(36), sa.ForeignKey("assets.id", ondelete="SET NULL")),
        sa.Column("place_name", sa.String(256), nullable=False, server_default=""),
        sa.Column("source", sa.String(64), nullable=False, server_default=""),
        sa.Column("source_no", sa.String(128), nullable=False, server_default=""),
        sa.Column("width", sa.String(16), nullable=False, server_default=""),
        sa.Column("height", sa.String(16), nullable=False, server_default=""),
        sa.Column("long_side", sa.String(16), nullable=False, server_default=""),
        sa.Column("grade", sa.String(16), nullable=False, server_default=""),
        sa.Column("rights", sa.String(64), nullable=False, server_default=""),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("is_base", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("origin", sa.String(16), nullable=False, server_default="import"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_lib_items_kuan_se", "lib_items", ["kuan", "se"])
    op.create_index("ix_lib_items_code", "lib_items", ["code"])


def downgrade() -> None:
    op.drop_index("ix_lib_items_code", table_name="lib_items")
    op.drop_index("ix_lib_items_kuan_se", table_name="lib_items")
    op.drop_table("lib_items")
