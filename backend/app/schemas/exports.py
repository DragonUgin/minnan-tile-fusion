from typing import Literal
from uuid import UUID

from pydantic import Field

from app.schemas.common import StrictModel


class ExportScope(StrictModel):
    task_ids: list[UUID]


class ExportInclude(StrictModel):
    original_assets: bool = False
    derived_assets: bool = False
    attempts: bool = False
    review_actions: bool = False


class ExportCreateRequest(StrictModel):
    format: Literal["json", "csv", "zip"]
    scope: ExportScope
    include: ExportInclude = Field(default_factory=ExportInclude)