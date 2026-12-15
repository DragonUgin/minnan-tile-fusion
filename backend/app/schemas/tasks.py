from typing import Any, Literal
from uuid import UUID

from pydantic import Field

from app.schemas.common import StrictModel

MAX_LOCK_VERSION = 2_147_483_647
MAX_PAGE = 1_000_000
MAX_PAGE_SIZE = 100

TaskStatus = Literal[
    "UPLOADED",
    "RECOGNIZING",
    "REVIEW_QUEUED",
    "REVIEWING",
    "RECOGNIZING_REVISION",
    "COMPLETED",
    "FAILED",
    "CANCELLED",
    "ARCHIVED",
]


class TaskLockRequest(StrictModel):
    expected_lock_version: int = Field(ge=0, le=MAX_LOCK_VERSION)


class AssignTaskRequest(TaskLockRequest):
    reviewer_id: UUID


class ReidentifyTaskRequest(TaskLockRequest):
    asset_version_id: UUID
    parent_attempt_id: UUID


class ReviewVersionCreateRequest(TaskLockRequest):
    base_version_id: UUID
    operations: list[dict[str, Any]] = Field(max_length=64)


class ReviewPreviewRequest(StrictModel):
    base_version_id: UUID
    operations: list[dict[str, Any]] = Field(max_length=64)


class ReviewPerspectiveSuggestionsRequest(StrictModel):
    asset_version_id: UUID


class ReviewUndoRedoRequest(TaskLockRequest):
    target_version_id: UUID


class ReviewConfirmRequest(TaskLockRequest):
    outcome: Literal["confirmed", "unable_to_determine"]
    pattern_id: UUID | None = None
    reason: str | None = Field(default=None, max_length=2000)
    asset_version_id: UUID
    parent_attempt_id: UUID
    add_to_sample: bool