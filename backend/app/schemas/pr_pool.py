from typing import Literal
from uuid import UUID

from pydantic import Field

from app.schemas.common import StrictModel

PRUserLabel = Literal["correct", "wrong", "same_parent", "not_in_library"]


class PRPoolCreateRequest(StrictModel):
    task_id: UUID
    candidate_pattern_id: UUID | None = None
    match_level: str | None = Field(default=None, max_length=32)
    user_label: PRUserLabel
    note: str | None = Field(default=None, max_length=2000)


class PRPoolReviewRequest(StrictModel):
    status: Literal["accepted", "rejected"]
    note: str | None = Field(default=None, max_length=2000)