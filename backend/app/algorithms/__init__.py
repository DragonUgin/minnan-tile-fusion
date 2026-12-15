"""闽南花砖识别纯算法层（无 FastAPI/SQLAlchemy 依赖）。

公开入口：
- TileRecognizer：build / build_real（默认拒绝）/ load / validate_package /
  recognize / save / set_thresholds / suggest_perspective；
- AlgorithmConfig 及各配置节：JSON 加载、严格校验、完整快照；
- SyntheticDatasetGenerator + SampleRecord + 数据集 manifest/隔离检查；
- 评估：predict_samples / compute_metrics / calibrate_thresholds /
  timing_summary / write_evaluation_outputs；
- 安全模型包：save_package / load_package / validate_semantics。

所有合成训练与评估必须携带 SYNTHETIC_ONLY_WARNING。
"""
from .config import (
    CONFIG_SCHEMA_VERSION,
    AlgorithmConfig,
    ColorConfig,
    CovarianceConfig,
    DistanceConfig,
    ImageConfig,
    PCAConfig,
    PyramidConfig,
    SiftConfig,
    ThresholdConfig,
    VocabularyConfig,
)
from .dataset import (
    SampleRecord,
    assert_isolation,
    build_dataset_manifest,
    check_isolation,
    require_real_mapping_manifest,
)
from .dto import (
    SYNTHETIC_MODEL_WARNING,
    SYNTHETIC_ONLY_WARNING,
    Candidate,
    FeatureGroupBoundary,
    PerspectiveSuggestion,
    QualityReport,
    RecognitionResult,
    RenderedOperation,
    WarningItem,
    WorkingImage,
)
from .errors import (
    WARN_NO_VALID_DESCRIPTORS,
    AlgorithmError,
    CovarianceUnstableError,
    DatasetIsolationError,
    GeometryValidationError,
    ImageDecodeError,
    ImagePixelLimitError,
    ImageTooLargeError,
    ImageUnsupportedError,
    ModelArtifactError,
    ModelBuildError,
    OperationRenderError,
    RealDataMappingRequiredError,
)
from .evaluation import (
    CALIBRATION_RULE,
    CalibrationResult,
    PredictionRecord,
    apply_thresholds,
    calibrate_thresholds,
    compute_metrics,
    create_report_dir,
    flatten_metrics,
    nearest_rank,
    predict_samples,
    timing_summary,
    write_evaluation_outputs,
)
from .model_package import (
    MODEL_SCHEMA_VERSION,
    attach_reports,
    canonical_hash,
    load_package,
    save_package,
    validate_semantics,
)
from .operations import render_operation_chain, suggest_perspective
from .preprocessing import decode_source, prepare_working_image, source_from_array
from .recognizer import (
    ALGORITHM_VERSION,
    TileRecognizer,
    library_versions,
    seed_everything,
)
from .synthetic import SyntheticDatasetGenerator

__all__ = [
    "ALGORITHM_VERSION",
    "CALIBRATION_RULE",
    "CONFIG_SCHEMA_VERSION",
    "MODEL_SCHEMA_VERSION",
    "SYNTHETIC_MODEL_WARNING",
    "SYNTHETIC_ONLY_WARNING",
    "WARN_NO_VALID_DESCRIPTORS",
    "AlgorithmConfig",
    "AlgorithmError",
    "CalibrationResult",
    "Candidate",
    "ColorConfig",
    "CovarianceConfig",
    "CovarianceUnstableError",
    "DatasetIsolationError",
    "DistanceConfig",
    "FeatureGroupBoundary",
    "GeometryValidationError",
    "ImageConfig",
    "ImageDecodeError",
    "ImagePixelLimitError",
    "ImageTooLargeError",
    "ImageUnsupportedError",
    "ModelArtifactError",
    "ModelBuildError",
    "OperationRenderError",
    "PCAConfig",
    "PerspectiveSuggestion",
    "PredictionRecord",
    "PyramidConfig",
    "QualityReport",
    "RealDataMappingRequiredError",
    "RecognitionResult",
    "RenderedOperation",
    "SampleRecord",
    "SiftConfig",
    "SyntheticDatasetGenerator",
    "ThresholdConfig",
    "TileRecognizer",
    "VocabularyConfig",
    "WarningItem",
    "WorkingImage",
    "apply_thresholds",
    "assert_isolation",
    "attach_reports",
    "build_dataset_manifest",
    "calibrate_thresholds",
    "canonical_hash",
    "check_isolation",
    "compute_metrics",
    "create_report_dir",
    "decode_source",
    "flatten_metrics",
    "library_versions",
    "load_package",
    "nearest_rank",
    "predict_samples",
    "prepare_working_image",
    "render_operation_chain",
    "require_real_mapping_manifest",
    "save_package",
    "seed_everything",
    "source_from_array",
    "suggest_perspective",
    "timing_summary",
    "validate_semantics",
    "write_evaluation_outputs",
]