from typing import Any, Literal
from uuid import UUID

from pydantic import Field

from app.schemas.common import StrictModel


class ModelBuildRequest(StrictModel):
    version: str = Field(min_length=1, max_length=64)
    config_version_id: UUID
    parent_model_version_id: UUID | None = None
    data_origin: Literal["synthetic", "real", "mixed"]
    sample_ids: list[UUID] | None = Field(default=None, max_length=10000)
    seed: dict[str, Any] = Field(default_factory=dict)


class ModelRollbackRequest(StrictModel):
    model_id: UUID