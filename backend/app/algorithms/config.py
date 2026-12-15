"""算法配置：强类型、可校验、可完整快照进模型 manifest。

所有数值超参数在此冻结并版本化；JSON 加载拒绝未知键。
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from .errors import GeometryValidationError

CONFIG_SCHEMA_VERSION = "algorithm-config/v1"


def _strict_dataclass(cls: type, data: dict[str, Any], section: str):
    if not isinstance(data, dict):
        raise GeometryValidationError(f"配置节 {section} 必须为对象")
    allowed = {f.name for f in fields(cls)}
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise GeometryValidationError(
            f"配置节 {section} 含未知键", {"unknown_keys": unknown}
        )
    return cls(**data)


@dataclass
class ImageConfig:
    max_bytes: int = 10 * 1024 * 1024  # 10 MiB
    max_pixels: int = 20_000_000
    max_working_side: int = 640
    composite_background: tuple[int, int, int] = (255, 255, 255)  # 白底，标定前默认
    overexposed_threshold: int = 250
    underexposed_threshold: int = 5
    exposure_warning_ratio: float = 0.5
    blur_warning_threshold: float = 60.0  # [TBD: 独立验证集标定]
    min_crop_area_ratio: float = 1e-4
    max_render_pixels: int = 4_000_000


@dataclass
class SiftConfig:
    descriptor_type: str = "rootsift"  # sift | rootsift；禁止 ORB
    n_features: int = 800
    n_octave_layers: int = 3
    contrast_threshold: float = 0.04
    edge_threshold: float = 10.0
    sigma: float = 1.6
    max_descriptors: int = 1000


@dataclass
class VocabularyConfig:
    size: int = 128  # K
    max_iter: int = 100
    epsilon: float = 0.5
    attempts: int = 3
    seed: int = 42
    max_total_descriptors: int = 60_000
    max_per_image: int = 300


@dataclass
class PyramidConfig:
    levels: tuple[int, ...] = (1, 2, 4)  # 每层每边 cell 数
    level_weights: tuple[float, ...] = (1.0, 0.5, 0.25)
    sublinear_tf: bool = False
    #: 归一化次序冻结：cell L2 -> 拼接 -> 全图特征组 L2
    normalization_order: str = "cell_l2_then_group_l2"


@dataclass
class ColorConfig:
    enabled: bool = True
    hsv_bins: tuple[int, int, int] = (8, 4, 4)
    cells_per_side: int = 1
    include_low_saturation: bool = True  # 低饱和像素计入直方图，规则入快照


@dataclass
class PCAConfig:
    enabled: bool = True
    n_components: int = 64  # 实际维数取样本/特征允许秩的安全上限
    whiten: bool = False
    svd_solver: str = "full"  # 确定性求解器
    seed: int = 42


@dataclass
class CovarianceConfig:
    estimator: str = "oas"  # ledoit_wolf | oas；[TBD: 独立验证结果]
    rcond: float = 1e-8  # 伪逆相对容差，截断小特征方向
    atol: float = 0.0


@dataclass
class DistanceConfig:
    top_k: int = 5
    similarity_lambda: float = 0.05  # λ >= 0，仅用于非概率相似度展示


@dataclass
class ThresholdConfig:
    """距离/间隔门控阈值。None 表示未标定，Top-1 不得判为通过。"""

    tau_distance: float | None = None
    tau_margin: float | None = None
    far_ceiling: float = 0.05  # 验证集阈值选择规则：FAR 上限
    calibration_version: str = "uncalibrated"


@dataclass
class AlgorithmConfig:
    schema_version: str = CONFIG_SCHEMA_VERSION
    config_version: str = "synthetic-dev"
    image: ImageConfig = field(default_factory=ImageConfig)
    sift: SiftConfig = field(default_factory=SiftConfig)
    vocabulary: VocabularyConfig = field(default_factory=VocabularyConfig)
    pyramid: PyramidConfig = field(default_factory=PyramidConfig)
    color: ColorConfig = field(default_factory=ColorConfig)
    pca: PCAConfig = field(default_factory=PCAConfig)
    covariance: CovarianceConfig = field(default_factory=CovarianceConfig)
    distance: DistanceConfig = field(default_factory=DistanceConfig)
    thresholds: ThresholdConfig = field(default_factory=ThresholdConfig)
    #: 特征组对角权重 G 的组标量；未标定全部为 1（G = I）。
    feature_group_weights: dict[str, float] = field(
        default_factory=lambda: {"bovw": 1.0, "color": 1.0}
    )

    def validate(self) -> None:
        img = self.image
        if img.max_bytes <= 0 or img.max_pixels <= 0 or img.max_working_side < 32:
            raise GeometryValidationError("图像字节/像素/工作边长限制必须为正")
        if len(img.composite_background) != 3 or any(
            not 0 <= int(c) <= 255 for c in img.composite_background
        ):
            raise GeometryValidationError("合成底色必须为 RGB[0,255]")
        sift = self.sift
        if sift.descriptor_type not in ("sift", "rootsift"):
            raise GeometryValidationError("descriptor_type 仅支持 sift/rootsift，禁止 ORB")
        if sift.n_features <= 0 or sift.max_descriptors <= 0:
            raise GeometryValidationError("SIFT n_features/max_descriptors 必须为正")
        voc = self.vocabulary
        if voc.size < 2 or voc.max_iter <= 0 or voc.attempts <= 0:
            raise GeometryValidationError("词典 K/max_iter/attempts 不合法")
        if voc.epsilon <= 0 or voc.max_total_descriptors < voc.size:
            raise GeometryValidationError("词典 epsilon/采样上限不合法")
        if voc.max_per_image <= 0:
            raise GeometryValidationError("每图描述子采样上限必须为正")
        pyr = self.pyramid
        if not pyr.levels or any(int(level) < 1 for level in pyr.levels):
            raise GeometryValidationError("金字塔层必须为正整数")
        if len(pyr.level_weights) != len(pyr.levels) or any(
            w <= 0 for w in pyr.level_weights
        ):
            raise GeometryValidationError("金字塔层级权重必须与层数一致且为正")
        if pyr.normalization_order != "cell_l2_then_group_l2":
            raise GeometryValidationError("归一化次序变更必须新建配置与模型版本")
        col = self.color
        if col.enabled:
            if len(col.hsv_bins) != 3 or any(int(b) < 1 for b in col.hsv_bins):
                raise GeometryValidationError("HSV 分箱必须为三个正整数")
            if col.cells_per_side < 1:
                raise GeometryValidationError("颜色空间 cell 数必须为正")
        if self.pca.enabled and self.pca.n_components < 1:
            raise GeometryValidationError("PCA n_components 必须为正")
        if self.covariance.estimator not in ("ledoit_wolf", "oas"):
            raise GeometryValidationError("协方差估计器仅支持 ledoit_wolf/oas")
        if self.covariance.rcond <= 0 or self.covariance.atol < 0:
            raise GeometryValidationError("伪逆容差不合法")
        if self.distance.top_k < 1 or self.distance.similarity_lambda < 0:
            raise GeometryValidationError("Top-K 必须 >=1 且 λ 必须非负")
        for name, weight in self.feature_group_weights.items():
            if not (weight > 0) or weight != weight or weight in (float("inf"),):
                raise GeometryValidationError(f"特征组权重必须为正有限数: {name}")
        for key in ("tau_distance", "tau_margin"):
            value = getattr(self.thresholds, key)
            if value is not None and not (value >= 0 and value == value and value != float("inf")):
                raise GeometryValidationError(f"{key} 必须为非负有限数或 null")
        if not 0 <= self.thresholds.far_ceiling <= 1:
            raise GeometryValidationError("far_ceiling 必须位于 [0,1]")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AlgorithmConfig:
        if not isinstance(data, dict):
            raise GeometryValidationError("算法配置必须为 JSON 对象")
        allowed = {f.name for f in fields(cls)}
        unknown = sorted(set(data) - allowed)
        if unknown:
            raise GeometryValidationError("算法配置含未知键", {"unknown_keys": unknown})
        kwargs: dict[str, Any] = dict(data)
        for section, section_cls in (
            ("image", ImageConfig),
            ("sift", SiftConfig),
            ("vocabulary", VocabularyConfig),
            ("pyramid", PyramidConfig),
            ("color", ColorConfig),
            ("pca", PCAConfig),
            ("covariance", CovarianceConfig),
            ("distance", DistanceConfig),
            ("thresholds", ThresholdConfig),
        ):
            if section in kwargs:
                kwargs[section] = _strict_dataclass(section_cls, kwargs[section], section)
        cfg = cls(**kwargs)
        cfg.validate()
        return cfg

    @classmethod
    def from_json_file(cls, path: str | Path) -> AlgorithmConfig:
        with open(path, encoding="utf-8") as fh:
            return cls.from_dict(json.load(fh))