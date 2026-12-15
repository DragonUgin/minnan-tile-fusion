from typing import Literal

from pydantic import Field, model_validator

from app.schemas.common import StrictModel


class PatternCreateRequest(StrictModel):
    code: str = Field(min_length=2, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]+$")
    name: str = Field(min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=4000)
    parent_pattern_id: str | None = Field(default=None, max_length=36)
    color_variant: str | None = Field(default=None, max_length=64)


class PatternPatchRequest(StrictModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=4000)
    parent_pattern_id: str | None = Field(default=None, max_length=36)
    color_variant: str | None = Field(default=None, max_length=64)
    status: Literal["active", "inactive"] | None = None

    @model_validator(mode="after")
    def require_change(self) -> "PatternPatchRequest":
        if all(
            value is None
            for value in (
                self.name,
                self.description,
                self.parent_pattern_id,
                self.color_variant,
                self.status,
            )
        ):
            raise ValueError("at least one field is required")
        return self


class AliasCreateRequest(StrictModel):
    alias: str = Field(min_length=1, max_length=128)
    source: str | None = Field(default=None, max_length=64)