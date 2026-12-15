from typing import Any, Literal

from pydantic import Field, model_validator

from app.algorithms.config import AlgorithmConfig
from app.algorithms.errors import AlgorithmError
from app.schemas.common import StrictModel


class ConfigDocument(StrictModel):
    """与 AlgorithmConfig.from_dict 对应的直接配置文档，不再使用旧包装格式。"""

    schema_version: Literal["algorithm-config/v1"] = "algorithm-config/v1"
    config_version: str = Field(default="synthetic-dev", min_length=1, max_length=128)
    image: dict[str, Any] = Field(default_factory=dict)
    sift: dict[str, Any] = Field(default_factory=dict)
    vocabulary: dict[str, Any] = Field(default_factory=dict)
    pyramid: dict[str, Any] = Field(default_factory=dict)
    color: dict[str, Any] = Field(default_factory=dict)
    pca: dict[str, Any] = Field(default_factory=dict)
    covariance: dict[str, Any] = Field(default_factory=dict)
    distance: dict[str, Any] = Field(default_factory=dict)
    thresholds: dict[str, Any] = Field(default_factory=dict)
    feature_group_weights: dict[str, float] = Field(
        default_factory=lambda: {"bovw": 1.0, "color": 1.0}
    )

    @model_validator(mode="after")
    def validate_algorithm_config(self) -> "ConfigDocument":
        try:
            AlgorithmConfig.from_dict(self.model_dump(mode="json"))
        except AlgorithmError as exc:
            raise ValueError(f"{exc.code}: {exc.message}") from exc
        return self


class ConfigCreateRequest(StrictModel):
    name: str = Field(min_length=1, max_length=128)
    version: str = Field(min_length=1, max_length=64)
    config: ConfigDocument


class ConfigPatchRequest(StrictModel):
    config: ConfigDocument