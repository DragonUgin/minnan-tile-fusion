"""算法层稳定错误码与类型化异常。

仅依赖 Python 标准库，不依赖 FastAPI/SQLAlchemy。
错误码与 docs/api.md、docs/review-contract.md 保持一致；
``MODEL_BUILD_FAILED`` 仅用于离线训练/评估脚本，不进入在线 API 契约。
"""
from __future__ import annotations

from typing import Any


class AlgorithmError(Exception):
    """算法层异常基类，携带稳定 code/message/details，不携带堆栈外泄。"""

    code: str = "INTERNAL_ERROR"

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details: dict[str, Any] = dict(details or {})

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}


class ImageDecodeError(AlgorithmError):
    code = "IMAGE_DECODE_FAILED"


class ImageUnsupportedError(AlgorithmError):
    code = "IMAGE_UNSUPPORTED"


class ImageTooLargeError(AlgorithmError):
    code = "IMAGE_TOO_LARGE"


class ImagePixelLimitError(AlgorithmError):
    code = "IMAGE_PIXEL_LIMIT_EXCEEDED"


class GeometryValidationError(AlgorithmError):
    """标准化坐标、多边形、四点等几何输入不合法。"""

    code = "VALIDATION_ERROR"


class OperationRenderError(AlgorithmError):
    """操作链几何合法但渲染失败。"""

    code = "PREVIEW_RENDER_FAILED"


class ModelArtifactError(AlgorithmError):
    """模型包 manifest/shape/dtype/finite/hash/大小校验失败。"""

    code = "MODEL_ARTIFACT_INVALID"


class CovarianceUnstableError(AlgorithmError):
    """协方差伪逆后仍无效、有效秩为零或产生非有限距离。"""

    code = "COVARIANCE_NUMERICALLY_UNSTABLE"


class RealDataMappingRequiredError(AlgorithmError):
    """真实数据训练门禁：缺少明确映射 manifest 或当前未获放行。"""

    code = "REAL_DATA_MAPPING_REQUIRED"


class DatasetIsolationError(AlgorithmError):
    """physical_tile_id/capture_batch_id 跨 split 冲突或未知类泄漏。"""

    code = "IMPORT_MAPPING_INVALID"


class ModelBuildError(AlgorithmError):
    """离线模型构建失败（词典样本不足、空簇、PCA 小样本等）。

    仅离线训练/评估使用，对应构建拒绝，不发布残缺模型。
    """

    code = "MODEL_BUILD_FAILED"


# 稳定警告码（warning，不使 attempt 失败）
WARN_NO_VALID_DESCRIPTORS = "NO_VALID_DESCRIPTORS"
WARN_GRAYSCALE_NO_COLOR = "GRAYSCALE_NO_COLOR_EVIDENCE"
WARN_BLUR_SUSPECTED = "QUALITY_BLUR_SUSPECTED"
WARN_EXPOSURE_SUSPECTED = "QUALITY_EXPOSURE_SUSPECTED"
WARN_PERSPECTIVE_UNAVAILABLE = "PERSPECTIVE_SUGGESTION_UNAVAILABLE"
WARN_SYNTHETIC_ONLY = "SYNTHETIC_ONLY"