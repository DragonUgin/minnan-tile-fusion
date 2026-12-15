"""资产生产线：从用户反馈（PR 池）到正式花砖库条目。

PR 池条目 accepted
  → ① 「进入标注」：取 recognition_task 原图，创建 annotation_task（pending）
  → ② 多砖标注工作台：点 4 点成砖、值得/不值得、纹样类别、最终形状 → 裁切图 + 透视成品图
       正式导出时 annotation_task 置 completed，并为每块导出砖创建 registration_task（pending）
  → ③ 登记：输入 final 成品图，点选 款/色/地/位/角，系统拼五段档号
  → ④ 写入正式花砖库（lib_items + patterns 款-色），PR 条目标记 processed
"""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.security import utc_now
from app.models.base import Base, new_uuid


class AnnotationTask(Base):
    """一次多砖标注：对应一张 recognition_task 的原图，在工作台里以 image_id 打开。"""

    __tablename__ = "annotation_tasks"
    __table_args__ = (
        Index("ix_annotation_tasks_pr", "pr_item_id"),
        Index("ix_annotation_tasks_status", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    pr_item_id: Mapped[str] = mapped_column(ForeignKey("pr_pool_items.id", ondelete="CASCADE"))
    task_id: Mapped[str] = mapped_column(ForeignKey("recognition_tasks.id", ondelete="RESTRICT"))
    image_id: Mapped[str] = mapped_column(String(128))  # 工作台里的图片 id（at_<id>）
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending / annotating / completed
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    brick_count: Mapped[int] = mapped_column(Integer, default=0)
    exported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class RegistrationTask(Base):
    """一块导出砖等待登记：输入 final 成品图，输出五段档号并写入花砖库。"""

    __tablename__ = "registration_tasks"
    __table_args__ = (
        Index("ix_registration_tasks_annotation", "annotation_task_id"),
        Index("ix_registration_tasks_status", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    annotation_task_id: Mapped[str] = mapped_column(ForeignKey("annotation_tasks.id", ondelete="CASCADE"))
    pr_item_id: Mapped[str] = mapped_column(ForeignKey("pr_pool_items.id", ondelete="CASCADE"))
    image_id: Mapped[str] = mapped_column(String(128))
    brick_id: Mapped[str] = mapped_column(String(16))
    final_image: Mapped[str] = mapped_column(String(512))  # 相对 annotation/dataset
    worth_cleaning: Mapped[bool] = mapped_column(Boolean, default=True)
    pattern_type: Mapped[str] = mapped_column(String(8), default="")
    final_shape: Mapped[str] = mapped_column(String(16), default="")
    width: Mapped[int] = mapped_column(Integer, default=0)
    height: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending / registered / skipped
    code: Mapped[str] = mapped_column(String(16), default="")  # 登记后的档号
    library_item_id: Mapped[str | None] = mapped_column(ForeignKey("lib_items.id", ondelete="SET NULL"))
    registered_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    registered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
