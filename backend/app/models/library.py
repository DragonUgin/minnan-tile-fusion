"""花砖库登记数据模型：沿用「花砖登记工具」的数据库设计（系列 → 款 → 配色 → 实例/档号 + 元素词典）。

与登记工具的对应关系：
- series      → ``lib_series``      系列表
- pattern     → ``lib_pattern``     款级描述表（挂在产品 ``patterns`` 行上，不重复编码）
- colorway    → ``lib_colorway``    配色表，``colorway_id`` 形如 ``021-1``
- instance    → ``lib_instance``    实例表，一个文件一行；档号 = 款-色-地-位-角
- element     → ``lib_element``     纹样元素词典
"""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.security import utc_now
from app.models.base import Base, TimestampMixin, new_uuid


class LibrarySeries(TimestampMixin, Base):
    __tablename__ = "lib_series"

    series_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), default="")
    frame_lang: Mapped[str] = mapped_column(String(256), default="")
    theme_style: Mapped[str] = mapped_column(String(256), default="")
    note: Mapped[str] = mapped_column(Text, default="")


class LibraryPattern(TimestampMixin, Base):
    """款级描述；主键即产品 ``patterns.id``。"""

    __tablename__ = "lib_pattern"

    pattern_id: Mapped[str] = mapped_column(
        ForeignKey("patterns.id", ondelete="CASCADE"), primary_key=True
    )
    series_id: Mapped[str | None] = mapped_column(
        ForeignKey("lib_series.series_id", ondelete="SET NULL")
    )
    std_name: Mapped[str] = mapped_column(String(128), default="")
    alias_name: Mapped[str] = mapped_column(String(256), default="")
    alias_src: Mapped[str] = mapped_column(String(256), default="")
    species_candidate: Mapped[str] = mapped_column(String(256), default="")
    species_status: Mapped[str] = mapped_column(String(32), default="未考据")
    role: Mapped[str] = mapped_column(String(16), default="unknown")  # center/border/corner/unknown
    pattern_type: Mapped[str] = mapped_column(String(16), default="")
    motif_desc: Mapped[str] = mapped_column(Text, default="")
    frame_desc: Mapped[str] = mapped_column(Text, default="")
    symmetry_frame: Mapped[str] = mapped_column(String(64), default="")
    symmetry_motif: Mapped[str] = mapped_column(String(64), default="")
    continuous: Mapped[str] = mapped_column(String(32), default="")
    grid_equal: Mapped[str] = mapped_column(String(32), default="")
    combo_mode: Mapped[str] = mapped_column(String(64), default="")
    shape: Mapped[str] = mapped_column(String(64), default="")
    size_note: Mapped[str] = mapped_column(String(128), default="")
    elements: Mapped[str] = mapped_column(String(512), default="")  # 元素配方，形如 莲花×1;卷草×4
    status: Mapped[str] = mapped_column(String(32), default="待命名")
    note: Mapped[str] = mapped_column(Text, default="")


class LibraryColorway(TimestampMixin, Base):
    __tablename__ = "lib_colorway"

    colorway_id: Mapped[str] = mapped_column(String(32), primary_key=True)  # 形如 021-1
    pattern_id: Mapped[str | None] = mapped_column(ForeignKey("patterns.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(128), default="")
    n_colors: Mapped[str] = mapped_column(String(32), default="")
    warm_cool: Mapped[str] = mapped_column(String(32), default="")
    value_order: Mapped[str] = mapped_column(String(64), default="")
    confusable_with: Mapped[str] = mapped_column(String(256), default="")
    note: Mapped[str] = mapped_column(Text, default="")


class LibraryInstance(Base):
    __tablename__ = "lib_instance"

    rel_path: Mapped[str] = mapped_column(
        String(1024), primary_key=True
    )  # 一个文件一行；档号可重复
    instance_id: Mapped[str] = mapped_column(String(64), default="")  # 档号 021-1-004-01-1
    pattern_id: Mapped[str | None] = mapped_column(ForeignKey("patterns.id", ondelete="SET NULL"))
    colorway_id: Mapped[str | None] = mapped_column(
        ForeignKey("lib_colorway.colorway_id", ondelete="SET NULL")
    )
    asset_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id", ondelete="SET NULL"))
    file: Mapped[str] = mapped_column(String(512), default="")
    place: Mapped[str] = mapped_column(String(32), default="")
    place_name: Mapped[str] = mapped_column(String(256), default="")
    pos: Mapped[str] = mapped_column(String(32), default="")
    region: Mapped[str] = mapped_column(String(32), default="")
    pano: Mapped[str] = mapped_column(String(256), default="")
    material: Mapped[str] = mapped_column(String(64), default="")
    shape: Mapped[str] = mapped_column(String(64), default="")
    size_cm: Mapped[str] = mapped_column(String(64), default="")
    relief: Mapped[str] = mapped_column(String(64), default="")
    lighting: Mapped[str] = mapped_column(String(64), default="")
    usage: Mapped[str] = mapped_column(String(128), default="")
    source: Mapped[str] = mapped_column(String(64), default="")
    rights: Mapped[str] = mapped_column(String(64), default="")
    basis: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(32), default="待标注")
    note: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class LibraryItem(Base):
    """登记表的一行 = 一张图。表头与《档号登记表》完全一致，档号 = 款-色-地-位-角。

    款|色 对应产品 ``patterns`` 的一行（编码 ``003-1``），同一行里由 ``pattern_id`` 指过去。
    """

    __tablename__ = "lib_items"
    __table_args__ = (
        Index("ix_lib_items_kuan_se", "kuan", "se"),
        Index("ix_lib_items_code", "code"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    code: Mapped[str] = mapped_column(String(16), default="")  # 档号
    kuan: Mapped[str] = mapped_column(String(8), default="")  # 款
    se: Mapped[str] = mapped_column(String(4), default="")  # 色
    di: Mapped[str] = mapped_column(String(8), default="")  # 地
    wei: Mapped[str] = mapped_column(String(4), default="")  # 位
    jiao: Mapped[str] = mapped_column(String(4), default="")  # 角
    pattern_id: Mapped[str | None] = mapped_column(ForeignKey("patterns.id", ondelete="SET NULL"))
    filename: Mapped[str] = mapped_column(String(512), default="")
    rel_path: Mapped[str] = mapped_column(String(1024), default="")  # 相对 storage_root/library
    asset_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id", ondelete="SET NULL"))
    place_name: Mapped[str] = mapped_column(String(256), default="")
    source: Mapped[str] = mapped_column(String(64), default="")
    source_no: Mapped[str] = mapped_column(String(128), default="")
    width: Mapped[str] = mapped_column(String(16), default="")
    height: Mapped[str] = mapped_column(String(16), default="")
    long_side: Mapped[str] = mapped_column(String(16), default="")
    grade: Mapped[str] = mapped_column(String(16), default="")  # 等级
    rights: Mapped[str] = mapped_column(String(64), default="")  # 权利
    note: Mapped[str] = mapped_column(Text, default="")
    is_base: Mapped[bool] = mapped_column(Boolean, default=False)  # 该款|色的基准图
    origin: Mapped[str] = mapped_column(String(16), default="import")  # import / register
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class LibraryElement(Base):
    __tablename__ = "lib_element"

    element_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    alias: Mapped[str] = mapped_column(String(128), default="")
    desc: Mapped[str] = mapped_column(String(512), default="")
    first_seen: Mapped[str] = mapped_column(String(256), default="")
