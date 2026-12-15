import importlib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from app.core.errors import AppError


@dataclass(frozen=True)
class ModelBuildInput:
    model_id: str
    version: str
    config: dict[str, Any]
    dataset_manifest: dict[str, Any]
    seed: dict[str, Any]
    load_sample_asset: Callable[[str], bytes]
    mapping_manifest: dict[str, Any] | None = None
    allow_real: bool = False


@dataclass(frozen=True)
class ModelBuildOutput:
    package_dir: Path
    manifest: dict[str, Any]
    evaluation_report: dict[str, Any] = field(default_factory=dict)


class ModelBuilderPort(Protocol):
    def __call__(
        self, request: ModelBuildInput, output_dir: str | Path
    ) -> ModelBuildOutput: ...


def load_model_builder() -> ModelBuilderPort:
    try:
        module = importlib.import_module("app.algorithms.builder")
    except ModuleNotFoundError as exc:
        raise AppError(503, "MODEL_BUILD_UNAVAILABLE", "算法模型构建端口尚未接入") from exc
    builder = getattr(module, "build_model", None)
    if not callable(builder):
        raise AppError(503, "MODEL_BUILD_UNAVAILABLE", "算法模型构建端口尚未接入")
    return builder