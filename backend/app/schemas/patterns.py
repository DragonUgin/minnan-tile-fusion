from typing import Literal

from pydantic import Field, model_validator

from app.schemas.common import StrictModel


class PatternCreateRequest(StrictModel):
    code: str = Field(min_length=2, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]+$")
    name: str = Field(min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=4000)


class PatternPatchRequest(StrictModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=4000)
    status: Literal["active", "inactive"] | None = None

    @model_validator(mode="after")
    def require_change(self) -> "PatternPatchRequest":
        if self.name is None and self.description is None and self.status is None:
            raise ValueError("at least one field is required")
        return self


class AliasCreateRequest(StrictModel):
    alias: str = Field(min_length=1, max_length=128)
    source: str | None = Field(default=None, max_length=64)