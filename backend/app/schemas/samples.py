from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from app.schemas.common import StrictModel

Split = Literal["train", "validation", "test"]
Confirmation = Literal["pending", "confirmed", "rejected"]
LabelRole = Literal["primary", "secondary", "candidate"]
DataOrigin = Literal["synthetic", "real", "mixed"]


class MappingLabel(StrictModel):
    pattern_code: str = Field(min_length=2, max_length=64)
    label_role: LabelRole = "secondary"
    confirmation_status: Confirmation = "pending"


class MappingEntry(StrictModel):
    pattern_code: str | None = Field(default=None, min_length=2, max_length=64)
    pattern_name: str | None = Field(default=None, max_length=128)
    relative_path: str = Field(min_length=1, max_length=1024)
    physical_tile_id: str | None = Field(default=None, max_length=128)
    capture_batch_id: str | None = Field(default=None, max_length=128)
    variant: str | None = Field(default=None, max_length=128)
    split: Split | None = None
    source: Literal["phone", "scan", "reflow", "import", "synthetic", "other"]
    aliases: list[str] = Field(default_factory=list, max_length=16)
    labels: list[MappingLabel] = Field(default_factory=list, max_length=32)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    metadata: dict[str, object] = Field(default_factory=dict)


class MappingDocument(StrictModel):
    schema_version: Literal["sample-mapping.v1"]
    items: list[MappingEntry] = Field(max_length=10000)


class SamplePatchRequest(StrictModel):
    physical_tile_id: str | None = Field(default=None, max_length=128)
    capture_batch_id: str | None = Field(default=None, max_length=128)
    variant: str | None = Field(default=None, max_length=128)
    split: Split | None = None
    source: Literal["phone", "scan", "reflow", "import", "synthetic", "other"] | None = None

    @model_validator(mode="after")
    def require_change(self) -> "SamplePatchRequest":
        if not self.model_fields_set:
            raise ValueError("at least one field is required")
        return self


class SampleLabelInput(StrictModel):
    pattern_id: UUID
    label_role: LabelRole
    confirmation_status: Confirmation = "confirmed"


class SampleLabelsRequest(StrictModel):
    labels: list[SampleLabelInput] = Field(min_length=1, max_length=32)


class SampleRejectRequest(StrictModel):
    reason: str = Field(min_length=3, max_length=512)


class ImportValidateRequest(StrictModel):
    source_root_key: str = Field(min_length=1, max_length=64)
    mapping_format: Literal["csv", "json"] | None = None
    mapping_asset_id: UUID | None = None
    expected_mapping_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def mapping_fields_together(self) -> "ImportValidateRequest":
        supplied = [
            self.mapping_format is not None,
            self.mapping_asset_id is not None,
            self.expected_mapping_sha256 is not None,
        ]
        if any(supplied) and not all(supplied):
            raise ValueError("mapping_format, mapping_asset_id and expected_mapping_sha256 are required together")
        return self


class ImportCommitRequest(StrictModel):
    validation_request_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    expected_lock_version: int = Field(ge=0)


class ImportCancelRequest(StrictModel):
    expected_lock_version: int | None = Field(default=None, ge=0)