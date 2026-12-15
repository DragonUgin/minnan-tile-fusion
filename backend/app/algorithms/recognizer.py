"""TileRecognizer：模型 build / validate / load / recognize 公开入口。

供后续 RecognitionService 直接调用；无 FastAPI/SQLAlchemy 依赖。
正式路线：预处理/质量门控 → SIFT/RootSIFT → cv.kmeans(KMEANS_PP_CENTERS) 词典
→ TF-IDF 空间金字塔 BoVW + HSV → 特征组对角权重 G（未标定 G=I）
→ PCA（仅训练拟合）→ 类原型 + 类内残差共享 LedoitWolf/OAS 协方差
→ 截断伪逆加权马氏 d² = (GΔ)ᵀΣ⁺(GΔ) → Top-K + 距离/间隔门控。
输出仅为人工复核建议，绝不自动确认类别。
"""
from __future__ import annotations

import json
import platform
import random
import sys
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import PIL
import sklearn

from .config import AlgorithmConfig, ThresholdConfig
from .covariance import SharedCovariance, fit_shared_covariance
from .dataset import (
    SampleRecord,
    assert_isolation,
    build_dataset_manifest,
    require_confirmed_real_library_manifest,
    require_real_mapping_manifest,
)
from .distance import DistanceRanker
from .dto import (
    REAL_REFERENCE_EVALUATION_WARNING,
    SYNTHETIC_MODEL_WARNING,
    SYNTHETIC_ONLY_WARNING,
    FeatureGroupBoundary,
    RecognitionResult,
    WarningItem,
)
from .encoding import (
    FeatureLayout,
    HSVEncoder,
    SpatialPyramidBoVW,
    assemble_features,
    build_layout,
)
from .errors import (
    WARN_NO_VALID_DESCRIPTORS,
    ModelBuildError,
    RealDataMappingRequiredError,
)
from .local_features import SIFTExtractor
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
from .projection import PCAModel
from .vocabulary import Vocabulary, assign_words, train_vocabulary

ALGORITHM_VERSION = "1.0.0"


def library_versions() -> dict[str, str]:
    return {
        "python": sys.version.split()[0],
        "numpy": np.__version__,
        "opencv": cv2.__version__,
        "pillow": PIL.__version__,
        "scikit-learn": sklearn.__version__,
        "platform": platform.platform(),
    }


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


class TileRecognizer:
    """已训练识别器。所有数组均为数值 NPZ 来源，无 pickle/joblib。"""

    def __init__(
        self,
        *,
        config: AlgorithmConfig,
        manifest: dict[str, Any],
        vocabulary: Vocabulary,
        bovw: SpatialPyramidBoVW,
        color_encoder: HSVEncoder | None,
        layout: FeatureLayout,
        pca: PCAModel,
        prototypes: np.ndarray,
        class_labels: list[str],
        covariance: SharedCovariance,
        dataset_manifest: dict[str, Any] | None = None,
    ) -> None:
        self.config = config
        self.manifest = manifest
        self.vocabulary = vocabulary
        self.bovw = bovw
        self.color_encoder = color_encoder
        self.layout = layout
        self.pca = pca
        self.prototypes = prototypes
        self.class_labels = class_labels
        self.covariance = covariance
        self.dataset_manifest = dataset_manifest
        self.group_weights = layout.group_weight_vector()
        self.extractor = SIFTExtractor(config.sift)
        self.ranker = DistanceRanker(
            prototypes,
            class_labels,
            covariance,
            config.distance,
            config.thresholds,
            model_version=self.model_version,
            config_version=config.config_version,
        )

    # ------------------------------------------------------------------ 属性
    @property
    def model_version(self) -> str:
        return str(self.manifest.get("model_version", ""))

    @property
    def data_origin(self) -> str:
        return str(self.manifest.get("data_origin", "synthetic"))

    @property
    def thresholds(self) -> ThresholdConfig:
        return self.config.thresholds

    # ------------------------------------------------------------------ 构建
    @classmethod
    def build(
        cls,
        samples: Sequence[SampleRecord],
        config: AlgorithmConfig,
        *,
        model_version: str | None = None,
        dataset_manifest: dict[str, Any] | None = None,
    ) -> TileRecognizer:
        """从合成样本构建模型。仅用 train 划分拟合词典/IDF/PCA/原型/协方差。

        真实或混合来源样本一律走 build_real 门禁，本方法拒绝。
        """
        config.validate()
        records = list(samples)
        if not records:
            raise ModelBuildError("训练样本为空")
        if any(s.data_origin != "synthetic" for s in records):
            raise RealDataMappingRequiredError(
                "build 仅支持合成数据；真实数据必须使用 build_real 且当前默认拒绝"
            )
        return cls._build_from_records(
            records,
            config,
            data_origin="synthetic",
            model_version=model_version,
            dataset_manifest=dataset_manifest,
            image_loader=lambda record: record.image,
            real_mapping=None,
        )

    @classmethod
    def _build_from_records(
        cls,
        records: Sequence[SampleRecord],
        config: AlgorithmConfig,
        *,
        data_origin: str,
        model_version: str | None,
        dataset_manifest: dict[str, Any] | None,
        image_loader: Callable[[SampleRecord], np.ndarray | None],
        real_mapping: dict[str, Any] | None,
    ) -> TileRecognizer:
        """逐样本加载图像后拟合模型；不在内存中同时保留全部原图。"""
        if data_origin not in {"synthetic", "real"}:
            raise ModelBuildError("仅支持 synthetic/real 数据来源构建模型")
        config.validate()
        records = list(records)
        if not records:
            raise ModelBuildError("训练样本为空")
        assert_isolation(records)
        train_records = [s for s in records if s.split == "train" and not s.is_unknown]
        if len({s.pattern_id for s in train_records}) < 2:
            raise ModelBuildError("训练集至少需要 2 个已知类")

        extractor = SIFTExtractor(config.sift)
        color_encoder = HSVEncoder(config.color) if config.color.enabled else None
        # 逐样本加载并提取特征，只保留描述子/尺寸/颜色向量，立即释放原图。
        kept: list[tuple[SampleRecord, Any, int, int, np.ndarray | None]] = []
        excluded: list[dict[str, str]] = []
        for record in train_records:
            image = image_loader(record)
            if image is None:
                excluded.append({"sample_id": record.sample_id, "reason": "IMAGE_NOT_LOADED"})
                continue
            source = source_from_array(image)
            working = prepare_working_image(source, config.image)
            features = extractor.extract(working.rgb)
            if features.count == 0:
                # 无有效描述子样本不进入词典/原型，记录排除原因，不制造零向量类别
                excluded.append(
                    {"sample_id": record.sample_id, "reason": WARN_NO_VALID_DESCRIPTORS}
                )
                continue
            height, width = working.rgb.shape[:2]
            color_vector = (
                color_encoder.transform(
                    working.rgb, color_evidence=working.quality.color_evidence
                )
                if color_encoder is not None
                else None
            )
            kept.append((record, features, width, height, color_vector))
            del working, source, image
        if not kept:
            raise ModelBuildError("训练集全部样本无有效描述子，拒绝构建残缺模型")

        vocabulary = train_vocabulary(
            [features.descriptors for _, features, _, _, _ in kept], config.vocabulary
        )
        bovw = SpatialPyramidBoVW(vocabulary.centers, config.pyramid)
        assignments = [
            assign_words(features.descriptors, vocabulary.centers)
            for _, features, _, _, _ in kept
        ]
        bovw.fit_idf(assignments)
        layout = build_layout(
            bovw.dimension,
            color_encoder.dimension if color_encoder is not None else None,
            config.feature_group_weights,
        )
        raw_features = []
        for (_, features, width, height, color_vector), words in zip(
            kept, assignments, strict=False
        ):
            bovw_vector = bovw.transform(features.keypoints, words, (width, height))
            raw_features.append(assemble_features(bovw_vector, color_vector, layout))
        raw_matrix = np.vstack(raw_features)
        # 特征组对角权重 G：未标定全 1（G=I）；PCA 在加权特征空间拟合
        group_weights = layout.group_weight_vector()
        weighted_matrix = raw_matrix * group_weights[None, :]
        pca = PCAModel.fit(weighted_matrix, config.pca)
        projected = pca.transform(weighted_matrix)

        class_labels = sorted({record.pattern_id for record, _, _, _, _ in kept})
        prototypes = []
        residuals = np.empty_like(projected)
        for label in class_labels:
            mask = np.array([record.pattern_id == label for record, _, _, _, _ in kept])
            prototype = projected[mask].mean(axis=0)  # 算术均值原型
            prototypes.append(prototype)
            residuals[mask] = projected[mask] - prototype  # 类内残差
        prototype_matrix = np.vstack(prototypes)
        covariance = fit_shared_covariance(residuals, config.covariance)

        if dataset_manifest is None:
            dataset_manifest = build_dataset_manifest(records, seed=config.vocabulary.seed)
        if not dataset_manifest.get("isolation", {}).get("passed"):
            raise ModelBuildError("数据集 manifest 隔离检查未通过")
        prefix = "real-" if data_origin == "real" else "syn-"
        version = model_version or (
            prefix
            + datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
            + "-"
            + uuid.uuid4().hex[:8]
        )
        if data_origin == "synthetic":
            synthetic_warning: str | None = SYNTHETIC_MODEL_WARNING
            evaluation_warning = SYNTHETIC_ONLY_WARNING
        else:
            synthetic_warning = None
            evaluation_warning = REAL_REFERENCE_EVALUATION_WARNING
        training: dict[str, Any] = {
            "n_train_samples_total": len(train_records),
            "n_train_samples_used": len(kept),
            "excluded": excluded,
            "group_weighting": "G 在拼接特征空间按组施加，PCA 于加权空间拟合；未标定 G=I",
        }
        manifest: dict[str, Any] = {
            "schema_version": MODEL_SCHEMA_VERSION,
            "model_version": version,
            "algorithm_version": ALGORITHM_VERSION,
            "created_at": _utc_now(),
            "data_origin": data_origin,
            "synthetic_warning": synthetic_warning,
            "evaluation_warning": evaluation_warning,
            "config": config.to_dict(),
            "thresholds": asdict(config.thresholds),
            "class_labels": class_labels,
            "feature_groups": layout.to_list(),
            "vocabulary": vocabulary.params,
            "idf": bovw.idf_stats,
            "pca": {
                **pca.params,
                "explained_variance_ratio_sum": pca.explained_variance_ratio_sum,
            },
            "covariance": {
                "estimator": covariance.estimator,
                "shrinkage": covariance.shrinkage,
                "effective_rank": covariance.effective_rank,
                "tolerance": covariance.tolerance,
                "residual_count": covariance.residual_count,
                "shared": True,
                "residual_definition": "x - mu_class(own)",
            },
            "seeds": {
                "python_random": config.vocabulary.seed,
                "numpy": config.vocabulary.seed,
                "opencv_rng": config.vocabulary.seed,
                "pca": config.pca.seed,
            },
            "dataset_manifest_hash": dataset_manifest.get("content_hash", ""),
            "dependencies": library_versions(),
            "training": training,
        }
        if data_origin == "real":
            if real_mapping is None:
                raise ModelBuildError("真实训练缺少映射 manifest，禁止生成真实模型")
            training["data_origin"] = "real"
            training["n_records_total"] = len(records)
            training["mapping_manifest_hash"] = canonical_hash(real_mapping)
            manifest["real_mapping"] = {
                "schema_version": real_mapping.get("schema_version"),
                "confirmed": real_mapping.get("confirmed"),
                "library": real_mapping.get("library"),
                "mapping_manifest_hash": canonical_hash(real_mapping),
            }
        recognizer = cls(
            config=config,
            manifest=manifest,
            vocabulary=vocabulary,
            bovw=bovw,
            color_encoder=color_encoder,
            layout=layout,
            pca=pca,
            prototypes=prototype_matrix,
            class_labels=class_labels,
            covariance=covariance,
            dataset_manifest=dataset_manifest,
        )
        # 保存前自检：确保数组组合可通过独立加载校验
        validate_semantics(manifest, recognizer._arrays())
        return recognizer

    @classmethod
    def build_real(
        cls,
        mapping_manifest: dict[str, Any] | None,
        config: AlgorithmConfig,
        *,
        model_version: str | None = None,
        dataset_manifest: dict[str, Any] | None = None,
        image_loader: Callable[[SampleRecord], np.ndarray | None] | None = None,
        allow_real: bool = False,
    ) -> TileRecognizer:
        """真实参考库训练入口：必须显式放行并提交已确认映射 manifest。"""
        if allow_real is not True:
            raise RealDataMappingRequiredError("真实训练仅允许在开发离线脚本或显式配置下运行")
        items = require_real_mapping_manifest(mapping_manifest)
        require_confirmed_real_library_manifest(mapping_manifest)
        records: list[SampleRecord] = []
        for item in items:
            records.append(
                SampleRecord(
                    sample_id=str(item["sample_id"]),
                    pattern_id=str(item["pattern_id"]),
                    physical_tile_id=str(item["physical_tile_id"]),
                    capture_batch_id=str(item["capture_batch_id"]),
                    split=str(item["split"]),
                    variant=str(item.get("variant") or "normal"),
                    data_origin="real",
                    sha256=str(item.get("sha256") or ""),
                    is_unknown=False,
                )
            )
        assert_isolation(records)
        if len({s.pattern_id for s in records if s.split == "train"}) < 2:
            raise ModelBuildError("训练集至少需要 2 个已知类")
        if image_loader is None or not callable(image_loader):
            raise RealDataMappingRequiredError("真实训练必须提供受控样本读取器 image_loader")
        if dataset_manifest is None or dataset_manifest.get("data_origin") != "real":
            raise ModelBuildError("真实训练必须提供 data_origin=real 的数据集 manifest")
        if not dataset_manifest.get("isolation", {}).get("passed"):
            raise ModelBuildError("数据集 manifest 隔离检查未通过")
        return cls._build_from_records(
            records,
            config,
            data_origin="real",
            model_version=model_version,
            dataset_manifest=dataset_manifest,
            image_loader=image_loader,
            real_mapping=mapping_manifest,
        )

    # ------------------------------------------------------------------ 保存/加载/校验
    def _arrays(self) -> dict[str, np.ndarray]:
        arrays = {
            "vocabulary_centers": np.ascontiguousarray(self.vocabulary.centers, np.float32),
            "idf": np.ascontiguousarray(self.bovw.idf, np.float32),
            "pca_mean": np.ascontiguousarray(self.pca.mean, np.float64),
            "pca_components": np.ascontiguousarray(self.pca.components, np.float64),
            "prototypes": np.ascontiguousarray(self.prototypes, np.float64),
            "cov_basis": np.ascontiguousarray(self.covariance.basis, np.float64),
            "cov_inv_eigenvalues": np.ascontiguousarray(
                self.covariance.inverse_eigenvalues, np.float64
            ),
            "feature_group_boundaries": np.array(
                [[g.start, g.end] for g in self.layout.groups], dtype=np.int64
            ),
            "group_weights": np.ascontiguousarray(self.group_weights, np.float64),
        }
        if self.pca.whitening_scale is not None:
            arrays["pca_whitening_scale"] = np.ascontiguousarray(
                self.pca.whitening_scale, np.float64
            )
        return arrays

    def save(self, package_dir: str | Path) -> dict[str, Any]:
        """写出 manifest.json + arrays.npz + 数据集 manifest 受控副本。"""
        self.manifest["config"] = self.config.to_dict()
        self.manifest["thresholds"] = asdict(self.config.thresholds)
        arrays = self._arrays()
        validate_semantics(self.manifest, arrays)
        manifest = save_package(package_dir, self.manifest, arrays)
        if self.dataset_manifest is not None:
            payload = json.dumps(
                self.dataset_manifest, ensure_ascii=False, indent=2, sort_keys=True
            ).encode("utf-8")
            manifest = attach_reports(package_dir, {"dataset_manifest.json": payload})
        self.manifest = manifest
        return manifest

    @classmethod
    def load(cls, package_dir: str | Path) -> TileRecognizer:
        loaded = load_package(package_dir)
        manifest = loaded.manifest
        arrays = loaded.arrays
        validate_semantics(manifest, arrays)
        config = AlgorithmConfig.from_dict(manifest["config"])
        threshold_data = manifest.get("thresholds") or {}
        if threshold_data:
            config.thresholds = ThresholdConfig(**threshold_data)
        centers = arrays["vocabulary_centers"]
        vocabulary = Vocabulary(centers=centers, params=manifest.get("vocabulary", {}))
        bovw = SpatialPyramidBoVW(centers, config.pyramid)
        bovw.idf = arrays["idf"].astype(np.float64)
        bovw.idf_stats = manifest.get("idf", {})
        color_encoder = HSVEncoder(config.color) if config.color.enabled else None
        groups = [
            FeatureGroupBoundary(
                name=str(item["name"]),
                start=int(item["start"]),
                end=int(item["end"]),
                weight=float(item.get("weight", 1.0)),
            )
            for item in manifest["feature_groups"]
        ]
        layout = FeatureLayout(groups=groups)
        pca = PCAModel(
            mean=arrays["pca_mean"].astype(np.float64),
            components=arrays["pca_components"].astype(np.float64),
            whitening_scale=(
                arrays["pca_whitening_scale"].astype(np.float64)
                if "pca_whitening_scale" in arrays
                else None
            ),
            params=manifest.get("pca", {}),
        )
        cov_info = manifest.get("covariance", {})
        covariance = SharedCovariance(
            basis=arrays["cov_basis"].astype(np.float64),
            inverse_eigenvalues=arrays["cov_inv_eigenvalues"].astype(np.float64),
            effective_rank=int(cov_info.get("effective_rank", arrays["cov_basis"].shape[1])),
            tolerance=float(cov_info.get("tolerance", 0.0)),
            estimator=str(cov_info.get("estimator", config.covariance.estimator)),
            shrinkage=float(cov_info.get("shrinkage", float("nan"))),
            residual_count=int(cov_info.get("residual_count", 0)),
        )
        dataset_manifest = None
        dataset_path = loaded.package_dir / "dataset_manifest.json"
        if dataset_path.is_file():
            with open(dataset_path, encoding="utf-8") as fh:
                dataset_manifest = json.load(fh)
        recognizer = cls(
            config=config,
            manifest=manifest,
            vocabulary=vocabulary,
            bovw=bovw,
            color_encoder=color_encoder,
            layout=layout,
            pca=pca,
            prototypes=arrays["prototypes"].astype(np.float64),
            class_labels=[str(x) for x in manifest["class_labels"]],
            covariance=covariance,
            dataset_manifest=dataset_manifest,
        )
        recognizer._self_check()
        return recognizer

    def _self_check(self) -> dict[str, Any]:
        """数值自检：原型处加权马氏距离为 0，Top-1 必须命中小类自身。"""
        zero = self.covariance.mahalanobis_squared(self.prototypes - self.prototypes)
        if not np.allclose(zero, 0.0, atol=1e-9):
            raise ModelBuildError("原型自距离自检失败")
        first = self.ranker.rank(self.prototypes[0], top_k=1)
        if not first or first[0].pattern_id != self.class_labels[0]:
            raise ModelBuildError("原型 Top-1 自检失败")
        return {"prototype_self_distance": "passed", "prototype_top1": "passed"}

    @classmethod
    def validate_package(cls, package_dir: str | Path) -> dict[str, Any]:
        """完整校验：hash/shape/dtype/finite/大小 + 语义 + 数值自检。"""
        loaded = load_package(package_dir)
        semantics = validate_semantics(loaded.manifest, loaded.arrays)
        recognizer = cls.load(package_dir)
        return {
            "package": semantics,
            "self_check": recognizer._self_check(),
            "model_version": recognizer.model_version,
            "data_origin": recognizer.data_origin,
            "synthetic_warning": loaded.manifest.get("synthetic_warning"),
            "manifest_hash": loaded.manifest_hash,
            "status": "passed",
        }

    def set_thresholds(
        self, thresholds: ThresholdConfig, calibration: dict[str, Any] | None = None
    ) -> None:
        """冻结验证集标定阈值；测试集不参与阈值选择。"""
        self.config.thresholds = thresholds
        self.ranker.thresholds = thresholds
        self.manifest["thresholds"] = asdict(thresholds)
        self.manifest["config"] = self.config.to_dict()
        if calibration is not None:
            self.manifest["calibration"] = calibration

    # ------------------------------------------------------------------ 识别
    def encode_projected(self, image_bytes: bytes) -> np.ndarray | None:
        """图片字节 → PCA 投影特征向量；无有效描述子时返回 None。

        与 recognize 的预处理/编码/投影流程完全一致，供样本级距离比较复用；
        只读预训练参数，不修改任何模型状态。
        """
        if not isinstance(image_bytes, (bytes, bytearray, memoryview)):
            raise ValueError("image_bytes 必须为图像字节")
        source = decode_source(bytes(image_bytes), self.config.image)
        working = prepare_working_image(source, self.config.image)
        features = self.extractor.extract(working.rgb)
        if features.count == 0:
            return None
        words = assign_words(features.descriptors, self.vocabulary.centers)
        height, width = working.rgb.shape[:2]
        bovw_vector = self.bovw.transform(features.keypoints, words, (width, height))
        color_vector = (
            self.color_encoder.transform(
                working.rgb, color_evidence=working.quality.color_evidence
            )
            if self.color_encoder is not None
            else None
        )
        raw_vector = assemble_features(bovw_vector, color_vector, self.layout)
        return self.pca.transform((raw_vector * self.group_weights)[None, :])[0]

    def projected_distance_squared(self, first: np.ndarray, second: np.ndarray) -> float:
        """投影空间加权马氏 d²；两个向量须来自 encode_projected。"""
        diff = np.asarray(first, dtype=np.float64) - np.asarray(second, dtype=np.float64)
        return float(self.covariance.mahalanobis_squared(diff))

    def recognize(
        self,
        image_bytes: bytes | None = None,
        *,
        rgb: np.ndarray | None = None,
        operations: Sequence[dict[str, Any]] | None = None,
        top_k: int | None = None,
        distance_mode: str = "weighted_mahalanobis",
        thresholds: ThresholdConfig | None = None,
    ) -> RecognitionResult:
        """识别入口：image_bytes 与 rgb 二选一。

        无有效描述子时 attempt 成功、返回 NO_VALID_DESCRIPTORS 警告与空候选；
        协方差数值问题抛 CovarianceUnstableError（COVARIANCE_NUMERICALLY_UNSTABLE），
        不静默退化为看似正常的低距离。
        """
        started = time.perf_counter()
        timings: dict[str, float] = {}
        if (image_bytes is None) == (rgb is None):
            raise ValueError("image_bytes 与 rgb 必须且只能提供一个")
        if image_bytes is not None:
            stage = time.perf_counter()
            source = decode_source(image_bytes, self.config.image)
            timings["decode_ms"] = (time.perf_counter() - stage) * 1000.0
        else:
            source = source_from_array(rgb)  # type: ignore[arg-type]
            timings["decode_ms"] = 0.0
        stage = time.perf_counter()
        rendered = None
        operation_records: list[dict[str, Any]] = []
        if operations is not None:
            rendered_image, records = render_operation_chain(
                source.image, operations, self.config.image
            )
            rendered = rendered_image
            operation_records = [r.to_dict() for r in records]
        working = prepare_working_image(source, self.config.image, rendered=rendered)
        timings["preprocess_ms"] = (time.perf_counter() - stage) * 1000.0

        stage = time.perf_counter()
        features = self.extractor.extract(working.rgb)
        timings["local_features_ms"] = (time.perf_counter() - stage) * 1000.0
        quality = working.quality
        quality.keypoint_count = features.count
        quality.descriptor_count = features.count
        warnings = list(working.warnings)
        diagnostics: dict[str, Any] = {
            "distance_mode": distance_mode,
            "effective_rank": self.covariance.effective_rank,
            "vocabulary_size": self.vocabulary.size,
            "raw_feature_dim": self.layout.dimension,
            "projected_dim": self.pca.output_dim,
            "zero_rootsift_vectors": features.zero_rootsift_vectors,
            "operation_records": operation_records,
            "algorithm_version": ALGORITHM_VERSION,
        }
        result = RecognitionResult(
            status="succeeded",
            candidates=[],
            quality=quality,
            warnings=warnings,
            diagnostics=diagnostics,
            model_version=self.model_version,
            config_version=self.config.config_version,
            data_origin=self.data_origin,
            synthetic_warning=(
                SYNTHETIC_MODEL_WARNING if self.data_origin == "synthetic" else None
            ),
        )
        if features.count == 0:
            warnings.append(
                WarningItem(
                    WARN_NO_VALID_DESCRIPTORS,
                    "未提取到有效局部描述子，返回空候选，任务应进入人工复核",
                    {"descriptor_type": self.config.sift.descriptor_type},
                )
            )
            timings["total_algorithm_ms"] = (time.perf_counter() - started) * 1000.0
            diagnostics["timing_ms"] = timings
            return result

        stage = time.perf_counter()
        words = assign_words(features.descriptors, self.vocabulary.centers)
        height, width = working.rgb.shape[:2]
        bovw_vector = self.bovw.transform(features.keypoints, words, (width, height))
        color_vector = (
            self.color_encoder.transform(
                working.rgb, color_evidence=quality.color_evidence
            )
            if self.color_encoder is not None
            else None
        )
        raw_vector = assemble_features(bovw_vector, color_vector, self.layout)
        timings["encoding_ms"] = (time.perf_counter() - stage) * 1000.0

        stage = time.perf_counter()
        projected = self.pca.transform((raw_vector * self.group_weights)[None, :])[0]
        candidates = self.ranker.rank(
            projected,
            mode=distance_mode,
            top_k=top_k,
            thresholds=thresholds,
            evidence={
                "descriptor_count": features.count,
                "color_evidence": quality.color_evidence,
                "feature_groups": self.layout.to_list(),
            },
        )
        timings["projection_distance_ms"] = (time.perf_counter() - stage) * 1000.0
        timings["total_algorithm_ms"] = (time.perf_counter() - started) * 1000.0
        diagnostics["timing_ms"] = timings
        result.candidates = candidates
        return result

    def suggest_perspective(
        self,
        image_bytes: bytes | None = None,
        *,
        rgb: np.ndarray | None = None,
    ):
        """自动四点建议（仅建议不应用）；失败返回 (None, warnings)。"""
        if (image_bytes is None) == (rgb is None):
            raise ValueError("image_bytes 与 rgb 必须且只能提供一个")
        source = (
            decode_source(image_bytes, self.config.image)
            if image_bytes is not None
            else source_from_array(rgb)  # type: ignore[arg-type]
        )
        working = prepare_working_image(source, self.config.image)
        from PIL import Image

        return suggest_perspective(Image.fromarray(working.rgb))


def seed_everything(seed: int) -> None:
    """离线脚本统一固定 Python/NumPy 种子（OpenCV 种子在词典训练处固定）。"""
    random.seed(seed)
    np.random.seed(seed)
    cv2.setRNGSeed(seed)