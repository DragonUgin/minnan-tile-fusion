"""算法层强类型 DTO。

仅使用 dataclasses 与 numpy，供后续 RecognitionService / review.v1 适配器调用；
不包含任何 FastAPI/SQLAlchemy/pydantic 依赖。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

#: 合成评估固定警告，必须出现在控制台、JSON、CSV 与报告标题。
SYNTHETIC_ONLY_WARNING = "SYNTHETIC_ONLY：合成评估，不代表真实闽南花砖识别效果"
#: 合成模型固定警告（docs/api.md 模型导入/构建响应语义）。
SYNTHETIC_MODEL_WARNING = "合成模型，不代表真实效果"
#: 真实参考库模型固定评估警告：查询图已进入参考库，评估结果不代表泛化准确率。
REAL_REFERENCE_EVALUATION_WARNING = "参考库检索演示；查询图已收录，不代表泛化准确率"
#: 相似度分数语义：非概率、未校准。
SCORE_SEMANTICS = "non_probability"


def jsonable(value: Any) -> Any:
    """将 dataclass/numpy 值递归转换为可 JSON 序列化的原生类型。"""
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    if isinstance(value, np.ndarray):
        return jsonable(value.tolist())
    if isinstance(value, np.generic):
        return value.item()
    if hasattr(value, "to_dict"):
        return value.to_dict()
    return value


@dataclass
class WarningItem:
    code: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": jsonable(self.details)}


@dataclass
class QualityReport:
    """结构化质量结果，不是“质量概率”。阈值未标定的项显式标记。"""

    decode_ok: bool = True
    source_format: str = ""
    source_width: int = 0
    source_height: int = 0
    working_width: int = 0
    working_height: int = 0
    channels: int = 3
    total_pixels: int = 0
    exif_orientation: int | None = None
    exif_transposed: bool = False
    had_alpha: bool = False
    grayscale_source: bool = False
    color_evidence: bool = True
    composite_background: tuple[int, int, int] = (255, 255, 255)
    working_scale: float = 1.0
    gray_min: int = 0
    gray_max: int = 0
    gray_p01: float = 0.0
    gray_p99: float = 0.0
    overexposed_ratio: float = 0.0
    underexposed_ratio: float = 0.0
    blur_score: float = 0.0
    blur_metric: str = "laplacian_variance/v1"
    blur_warning: bool = False
    exposure_warning: bool = False
    keypoint_count: int = 0
    descriptor_count: int = 0
    #: 花砖边界完整性/疑似多块检测阈值未标定，不伪造结论。
    boundary_assessment: str = "not_calibrated"

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self.__dict__)


@dataclass
class WorkingImage:
    """EXIF 规范化、白底合成并限制边长后的 RGB 工作图。"""

    rgb: np.ndarray  # (H, W, 3) uint8，RGB 色彩空间
    quality: QualityReport
    warnings: list[WarningItem] = field(default_factory=list)


@dataclass
class FeatureGroupBoundary:
    """拼接向量中的特征组边界，供对角权重 G 与证据摘要使用。"""

    name: str
    start: int
    end: int
    weight: float = 1.0

    @property
    def dimension(self) -> int:
        return self.end - self.start

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "start": self.start, "end": self.end, "weight": self.weight}


@dataclass
class Candidate:
    """Top-K 候选建议。gate_passed 仅表示阈值建议，绝不等于人工确认。"""

    pattern_id: str
    rank: int
    distance: float
    distance_squared: float
    margin: float | None  # 与下一候选的距离间隔；单候选/末位为 None
    similarity_score: float | None  # exp(-λ d²)，非概率、未校准
    gate_passed: bool
    model_version: str
    config_version: str
    score_semantics: str = SCORE_SEMANTICS
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self.__dict__)


@dataclass
class PerspectiveSuggestion:
    """自动四点建议，仅建议不自动应用；失败时不伪造。"""

    suggestion_id: str
    source_quad: list[tuple[float, float]]  # 左上/右上/右下/左下，标准化坐标
    basis: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self.__dict__)


@dataclass
class RecognitionResult:
    """识别 attempt 结果：Top-K 建议 + 质量 + 警告 + 净化诊断。"""

    status: str = "succeeded"
    candidates: list[Candidate] = field(default_factory=list)
    quality: QualityReport = field(default_factory=QualityReport)
    warnings: list[WarningItem] = field(default_factory=list)
    diagnostics: dict[str, Any] = field(default_factory=dict)
    model_version: str = ""
    config_version: str = ""
    data_origin: str = "synthetic"
    synthetic_warning: str | None = SYNTHETIC_MODEL_WARNING

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "candidates": [c.to_dict() for c in self.candidates],
            "quality": self.quality.to_dict(),
            "warnings": [w.to_dict() for w in self.warnings],
            "diagnostics": jsonable(self.diagnostics),
            "model_version": self.model_version,
            "config_version": self.config_version,
            "data_origin": self.data_origin,
            "synthetic_warning": self.synthetic_warning,
        }


@dataclass
class RenderedOperation:
    """操作链中单个操作的规范化记录（含输入/输出画布尺寸）。"""

    index: int
    type: str
    input_size: tuple[int, int]
    output_size: tuple[int, int]
    params: dict[str, Any] = field(default_factory=dict)
    audit_only: bool = False

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self.__dict__)