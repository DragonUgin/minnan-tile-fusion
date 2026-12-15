"""独立、严格的 review.v1 传输 DTO 与规范化哈希工具。"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal, TypeAlias
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    TypeAdapter,
    model_validator,
)

REVIEW_SCHEMA_VERSION = "review.v1"
SYNTHETIC_MODEL_WARNING = "合成模型，不代表真实效果"


def _utc_datetime(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise ValueError("datetime must be UTC and timezone-aware")
    return value


def _validate_json_value(value: Any, depth: int = 0) -> Any:
    """限制自由 JSON 证据/诊断的深度、大小、字符串和非有限数值。"""
    if depth > 12:
        raise ValueError("JSON nesting is too deep")
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        if len(value) > 4096:
            raise ValueError("JSON string is too long")
        return value
    if isinstance(value, int):
        if abs(value) > 2**63 - 1:
            raise ValueError("JSON integer is out of range")
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("JSON float must be finite")
        return value
    if isinstance(value, list):
        if len(value) > 512:
            raise ValueError("JSON array is too long")
        for item in value:
            _validate_json_value(item, depth + 1)
        return value
    if isinstance(value, dict):
        if len(value) > 128:
            raise ValueError("JSON object has too many members")
        for key, item in value.items():
            if not isinstance(key, str) or not key or len(key) > 128:
                raise ValueError("JSON object key is invalid")
            _validate_json_value(item, depth + 1)
        return value
    raise ValueError("value must contain JSON-native types only")


def _point_input(value: Any) -> Any:
    if isinstance(value, dict):
        if set(value) != {"x", "y"}:
            raise ValueError("point object must contain exactly x and y")
        return [value["x"], value["y"]]
    if isinstance(value, (list, tuple)):
        if len(value) != 2:
            raise ValueError("point must contain exactly two coordinates")
        return value
    raise ValueError("point must be [x, y] or {x, y}")


def _normalize_quarter_turns(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("quarter_turns must be an integer")
    return value % 4


def _normalize_interpolation(value: Any) -> Any:
    return "linear" if value == "bilinear" else value


Sha256: TypeAlias = Annotated[
    str, Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
]
IdempotencyKey: TypeAlias = Annotated[
    str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")
]
BoundedText: TypeAlias = Annotated[str, Field(min_length=1, max_length=128)]
UtcDatetime: TypeAlias = Annotated[datetime, AfterValidator(_utc_datetime)]
FiniteFloat: TypeAlias = Annotated[float, Field(allow_inf_nan=False)]
UnitFloat: TypeAlias = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]
JsonObject: TypeAlias = Annotated[dict[str, Any], AfterValidator(_validate_json_value)]
Point: TypeAlias = Annotated[
    tuple[UnitFloat, UnitFloat],
    BeforeValidator(_point_input),
    PlainSerializer(
        lambda point: [point[0], point[1]], return_type=list[float], when_used="always"
    ),
]
ReviewJobStatus: TypeAlias = Literal[
    "pending",
    "submitted",
    "running",
    "succeeded",
    "failed",
    "timed_out",
    "cancelled",
    "superseded",
]


class ReviewV1Model(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        allow_inf_nan=False,
        validate_default=True,
        validate_assignment=True,
    )


class VersionedReviewModel(ReviewV1Model):
    schema_version: Literal["review.v1"]


class NormalizedRect(ReviewV1Model):
    x: UnitFloat
    y: UnitFloat
    width: Annotated[float, Field(gt=0.0, le=1.0, allow_inf_nan=False)]
    height: Annotated[float, Field(gt=0.0, le=1.0, allow_inf_nan=False)]

    @model_validator(mode="after")
    def within_canvas(self) -> NormalizedRect:
        if self.x + self.width > 1.0 or self.y + self.height > 1.0:
            raise ValueError("rectangle must be within the normalized input canvas")
        return self


class OutputSize(ReviewV1Model):
    width: int = Field(ge=1, le=16_384)
    height: int = Field(ge=1, le=16_384)

    @model_validator(mode="after")
    def bounded_pixels(self) -> OutputSize:
        if self.width * self.height > 100_000_000:
            raise ValueError("output_size exceeds the pixel limit")
        return self


class CropRectOperation(ReviewV1Model):
    type: Literal["crop_rect"]
    rect: NormalizedRect


class RotateOperation(ReviewV1Model):
    type: Literal["rotate"]
    angle_degrees: FiniteFloat
    direction: Literal["clockwise", "counterclockwise"] = "clockwise"
    expand_canvas: bool = True


class Rotate90Operation(ReviewV1Model):
    type: Literal["rotate_90"]
    quarter_turns: Annotated[int, BeforeValidator(_normalize_quarter_turns)] = Field(
        ge=0, le=3
    )


class MaskRectOperation(ReviewV1Model):
    type: Literal["mask_rect"]
    mode: Literal["keep", "remove"]
    rect: NormalizedRect


class MaskPolygonOperation(ReviewV1Model):
    type: Literal["mask_polygon"]
    mode: Literal["keep", "remove"]
    points: list[Point] = Field(min_length=3, max_length=64)


class PerspectiveRectifyOperation(ReviewV1Model):
    type: Literal["perspective_rectify"]
    source_quad: list[Point] = Field(min_length=4, max_length=4)
    output_size: OutputSize
    interpolation: Annotated[
        Literal["linear", "nearest", "cubic"], BeforeValidator(_normalize_interpolation)
    ] = "linear"
    border_mode: Literal["constant", "replicate"] = "constant"


class PerspectiveSuggestionAppliedOperation(ReviewV1Model):
    type: Literal["perspective_suggestion_applied"]
    suggestion_id: BoundedText
    source_quad: list[Point] = Field(min_length=4, max_length=4)


Operation: TypeAlias = Annotated[
    CropRectOperation
    | RotateOperation
    | Rotate90Operation
    | MaskRectOperation
    | MaskPolygonOperation
    | PerspectiveRectifyOperation
    | PerspectiveSuggestionAppliedOperation,
    Field(discriminator="type"),
]
_OPERATION_ADAPTER = TypeAdapter(Operation)


def normalize_operations(operations: Any) -> list[dict[str, Any]]:
    """按原顺序返回算法层可直接消费的规范化操作字典。"""
    if operations is None:
        return []
    if not isinstance(operations, (list, tuple)):
        raise TypeError("operations must be an array")
    return [
        _OPERATION_ADAPTER.validate_python(operation).model_dump(
            mode="json", exclude_none=True
        )
        for operation in operations
    ]


class ReviewJob(ReviewV1Model):
    job_id: UUID
    request_id: UUID
    idempotency_key: IdempotencyKey
    request_hash: Sha256
    submitted_at: UtcDatetime
    deadline_at: UtcDatetime
    attempt_number: int = Field(default=0, ge=0, le=2**31 - 1)

    @model_validator(mode="after")
    def valid_deadline(self) -> ReviewJob:
        if self.deadline_at <= self.submitted_at:
            raise ValueError("deadline_at must be later than submitted_at")
        return self


class ReviewTaskContext(ReviewV1Model):
    task_id: UUID
    status_snapshot: Literal[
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
    lock_version: int = Field(ge=0, le=2**31 - 1)
    priority: int = Field(default=0, ge=-100_000, le=100_000)


class ReviewAttemptContext(ReviewV1Model):
    attempt_id: UUID
    parent_attempt_id: UUID | None = None
    sequence_no: int = Field(ge=1, le=2**31 - 1)
    trigger_type: Literal["initial", "explicit_reidentify", "retry"]


class ReviewAssetVersion(ReviewV1Model):
    version_id: UUID
    parent_version_id: UUID | None = None
    content_sha256: Sha256
    operation_chain: list[Operation] = Field(default_factory=list, max_length=64)


class ReviewAssetReference(ReviewV1Model):
    asset_id: UUID
    role: Literal["original", "current", "preview"]
    sha256: Sha256
    byte_size: int = Field(gt=0, le=2**63 - 1)
    media_type: BoundedText
    width: int = Field(ge=1, le=100_000)
    height: int = Field(ge=1, le=100_000)
    download_url: str | None = Field(default=None, min_length=1, max_length=2048)


class ReviewCandidate(ReviewV1Model):
    pattern_id: UUID
    code: str = Field(min_length=1, max_length=64)
    name: BoundedText
    rank: int = Field(ge=1, le=32)
    distance: FiniteFloat
    distance_squared: FiniteFloat
    margin: FiniteFloat | None = None
    similarity_score: FiniteFloat | None = None
    score_semantics: Literal["non_probability"] = "non_probability"
    gate_passed: bool
    model_version: str = Field(min_length=1, max_length=64)
    config_version: str = Field(min_length=1, max_length=64)
    threshold_version: str = Field(min_length=1, max_length=64)
    evidence: JsonObject = Field(default_factory=dict)


class ReviewWarning(ReviewV1Model):
    code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Z][A-Z0-9_]*$")
    message: str = Field(min_length=1, max_length=512)
    details: JsonObject = Field(default_factory=dict)


class ReviewRecognition(ReviewV1Model):
    candidates: list[ReviewCandidate] = Field(default_factory=list, max_length=32)
    quality: JsonObject = Field(default_factory=dict)
    warnings: list[ReviewWarning] = Field(default_factory=list, max_length=128)
    diagnostics: JsonObject = Field(default_factory=dict)


class ReviewModel(ReviewV1Model):
    model_version: str = Field(min_length=1, max_length=64)
    config_version: str = Field(min_length=1, max_length=64)
    artifact_manifest_hash: Sha256 | None = None
    data_origin: Literal["synthetic", "real", "mixed"]
    synthetic_warning: str | None = Field(default=None, max_length=256)

    @model_validator(mode="before")
    @classmethod
    def default_synthetic_warning(cls, value: Any) -> Any:
        if isinstance(value, dict) and value.get("data_origin") == "synthetic":
            value = dict(value)
            if value.get("synthetic_warning") is None:
                value["synthetic_warning"] = SYNTHETIC_MODEL_WARNING
        return value

    @model_validator(mode="after")
    def valid_origin_warning(self) -> ReviewModel:
        if self.data_origin == "synthetic":
            if self.synthetic_warning != SYNTHETIC_MODEL_WARNING:
                raise ValueError("synthetic models must carry the fixed synthetic warning")
        elif self.synthetic_warning is not None:
            raise ValueError("non-synthetic models must not carry a synthetic warning")
        return self


class ReviewCapabilities(ReviewV1Model):
    candidates: bool = True
    perspective_suggestions: bool = True
    quality_checks: bool = True


class ReviewCallbackTarget(ReviewV1Model):
    callback_url: str = Field(min_length=1, max_length=2048)
    credential_reference: BoundedText
    signature_versions: list[
        Annotated[str, Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")]
    ] = Field(min_length=1, max_length=8)


class ReviewRequest(VersionedReviewModel):
    job: ReviewJob
    task: ReviewTaskContext
    attempt: ReviewAttemptContext
    asset_version: ReviewAssetVersion
    assets: list[ReviewAssetReference] = Field(min_length=1, max_length=16)
    recognition: ReviewRecognition | None = None
    model: ReviewModel | None = None
    capabilities: ReviewCapabilities
    callback: ReviewCallbackTarget | None = None


class ReviewError(ReviewV1Model):
    code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Z][A-Z0-9_]*$")
    message: str = Field(min_length=1, max_length=512)
    request_id: UUID
    details: JsonObject = Field(default_factory=dict)


class ReviewPerspectiveSuggestion(ReviewV1Model):
    suggestion_id: BoundedText
    source_quad: list[Point] = Field(min_length=4, max_length=4)
    basis: JsonObject = Field(default_factory=dict)


class ReviewResult(VersionedReviewModel):
    job_id: UUID
    request_id: UUID
    idempotency_key: IdempotencyKey
    request_hash: Sha256
    status: Literal["succeeded", "failed"]
    attempt_id: UUID
    task_id: UUID
    candidates: list[ReviewCandidate] = Field(default_factory=list, max_length=32)
    quality: JsonObject = Field(default_factory=dict)
    perspective_suggestions: list[ReviewPerspectiveSuggestion] = Field(
        default_factory=list, max_length=16
    )
    artifacts: list[ReviewAssetReference] = Field(default_factory=list, max_length=16)
    warnings: list[ReviewWarning] = Field(default_factory=list, max_length=128)
    diagnostics: JsonObject = Field(default_factory=dict)
    error: ReviewError | None = None
    completed_at: UtcDatetime

    @model_validator(mode="after")
    def valid_status_error(self) -> ReviewResult:
        if self.status == "succeeded" and self.error is not None:
            raise ValueError("a succeeded result must not contain an error")
        if self.status == "failed" and self.error is None:
            raise ValueError("a failed result requires an error")
        return self


class ReviewAccepted(VersionedReviewModel):
    job_id: UUID
    request_id: UUID
    idempotency_key: IdempotencyKey
    request_hash: Sha256
    status: ReviewJobStatus
    accepted_at: UtcDatetime
    result: ReviewResult | None = None


class ReviewStatus(VersionedReviewModel):
    job_id: UUID
    request_id: UUID
    idempotency_key: IdempotencyKey
    request_hash: Sha256
    task_id: UUID
    attempt_id: UUID
    status: ReviewJobStatus
    result: ReviewResult | None = None
    error: ReviewError | None = None
    updated_at: UtcDatetime


class ReviewHealth(VersionedReviewModel):
    status: Literal["ok", "unavailable"]



class ReviewCallback(VersionedReviewModel):
    event_id: UUID
    event_hash: Sha256
    occurred_at: UtcDatetime
    status: ReviewStatus


def canonical_review_request(request: ReviewRequest) -> dict[str, Any]:
    """返回哈希输入；排除传输重试字段和自引用哈希，保持操作顺序。"""
    payload = request.model_dump(mode="json")
    job = payload["job"]
    job.pop("idempotency_key", None)
    job.pop("attempt_number", None)
    job.pop("request_hash", None)
    return payload


def _canonical_hash(payload: Any) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def review_request_hash(request: ReviewRequest) -> str:
    return _canonical_hash(canonical_review_request(request))


def review_callback_hash(callback: ReviewCallback) -> str:
    payload = callback.model_dump(mode="json")
    payload.pop("event_hash", None)
    return _canonical_hash(payload)


__all__ = [
    "REVIEW_SCHEMA_VERSION",
    "SYNTHETIC_MODEL_WARNING",
    "Operation",
    "Point",
    "NormalizedRect",
    "OutputSize",
    "CropRectOperation",
    "RotateOperation",
    "Rotate90Operation",
    "MaskRectOperation",
    "MaskPolygonOperation",
    "PerspectiveRectifyOperation",
    "PerspectiveSuggestionAppliedOperation",
    "ReviewJobStatus",
    "ReviewJob",
    "ReviewTaskContext",
    "ReviewAttemptContext",
    "ReviewAssetVersion",
    "ReviewAssetReference",
    "ReviewCandidate",
    "ReviewRecognition",
    "ReviewModel",
    "ReviewCapabilities",
    "ReviewCallbackTarget",
    "ReviewRequest",
    "ReviewWarning",
    "ReviewError",
    "ReviewPerspectiveSuggestion",
    "ReviewResult",
    "ReviewAccepted",
    "ReviewStatus",
    "ReviewHealth",
    "ReviewCallback",
    "normalize_operations",
    "canonical_review_request",
    "review_request_hash",
    "review_callback_hash",
]