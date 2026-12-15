"""ModelBuildInput 到 TileRecognizer 目录包的真实构建适配器。"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from app.services.model_gateway import ModelBuildInput, ModelBuildOutput

from .config import AlgorithmConfig
from .dataset import (
    SampleRecord,
    build_dataset_manifest,
    require_confirmed_real_library_manifest,
    require_real_mapping_manifest,
)
from .dto import (
    REAL_REFERENCE_EVALUATION_WARNING,
    SYNTHETIC_MODEL_WARNING,
    SYNTHETIC_ONLY_WARNING,
)
from .errors import ModelBuildError, RealDataMappingRequiredError
from .model_package import canonical_hash
from .preprocessing import decode_source
from .recognizer import TileRecognizer, seed_everything


def build_model(
    request: ModelBuildInput, output_dir: str | Path
) -> ModelBuildOutput:
    """加载冻结样本，执行真实训练并保存 manifest.json + arrays.npz。"""
    config = AlgorithmConfig.from_dict(request.config)
    dataset_manifest = request.dataset_manifest
    data_origin = dataset_manifest.get("data_origin")
    if data_origin not in {"synthetic", "real"}:
        raise RealDataMappingRequiredError(
            "当前仅允许合成或已确认参考库真实数据构建，mixed 等来源禁止"
        )
    items = dataset_manifest.get("items")
    if not isinstance(items, list) or not items:
        raise ModelBuildError("数据集 manifest 缺少非空 items")
    seed = _dataset_seed(dataset_manifest.get("seed", config.vocabulary.seed))
    if seed != config.vocabulary.seed:
        raise ModelBuildError("数据集seed与已发布AlgorithmConfig不一致")
    config.validate()
    seed_everything(seed)
    if data_origin == "real":
        return _build_real_model(request, output_dir, config, dataset_manifest, items, seed)

    records: list[SampleRecord] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise ModelBuildError("数据集样本项必须为对象", {"index": index})
        if item.get("data_origin") != "synthetic":
            raise RealDataMappingRequiredError("真实或混合样本不得进入合成构建")
        sample_id = _required_text(item, "sample_id", index)
        payload = request.load_sample_asset(sample_id)
        actual_hash = hashlib.sha256(payload).hexdigest()
        if actual_hash != item.get("sha256"):
            raise ModelBuildError(
                "样本资产 SHA-256 与冻结数据集不一致",
                {"sample_id": sample_id, "index": index},
            )
        source = decode_source(payload, config.image)
        rgb = _source_rgb(source.image, config.image.composite_background)
        records.append(
            SampleRecord(
                sample_id=sample_id,
                pattern_id=_required_text(item, "pattern_id", index),
                physical_tile_id=_required_text(item, "physical_tile_id", index),
                capture_batch_id=_required_text(item, "capture_batch_id", index),
                split=_required_text(item, "split", index),
                variant=str(item.get("variant") or "normal"),
                data_origin="synthetic",
                sha256=actual_hash,
                is_unknown=bool(item.get("is_unknown", False)),
                image=rgb,
            )
        )

    rebuilt_manifest = build_dataset_manifest(records, seed=seed)
    if canonical_hash(rebuilt_manifest) != canonical_hash(dataset_manifest):
        raise ModelBuildError("数据集 manifest 内容或 content_hash 与冻结样本不一致")

    package_dir = Path(output_dir)
    recognizer = TileRecognizer.build(
        records,
        config,
        model_version=request.version,
        dataset_manifest=dataset_manifest,
    )
    manifest = recognizer.save(package_dir)
    report: dict[str, Any] = {
        "schema_version": "model-evaluation.v1",
        "status": "not_evaluated",
        "model_id": request.model_id,
        "model_version": request.version,
        "data_origin": "synthetic",
        "synthetic_warning": SYNTHETIC_MODEL_WARNING,
        "evaluation_warning": SYNTHETIC_ONLY_WARNING,
        "training": manifest.get("training", {}),
        "seed_request": request.seed,
    }
    return ModelBuildOutput(
        package_dir=package_dir,
        manifest=manifest,
        evaluation_report=report,
    )


def _build_real_model(
    request: ModelBuildInput,
    output_dir: str | Path,
    config: AlgorithmConfig,
    dataset_manifest: dict[str, Any],
    items: list[Any],
    seed: int,
) -> ModelBuildOutput:
    """真实参考库分支：显式放行 + 已确认映射 + 受控资产逐样本哈希校验。"""
    if request.allow_real is not True:
        raise RealDataMappingRequiredError("真实训练仅允许在开发离线脚本或显式配置下运行")
    mapping_manifest = request.mapping_manifest
    if mapping_manifest is None:
        embedded = dataset_manifest.get("mapping_manifest")
        mapping_manifest = embedded if isinstance(embedded, dict) else None
    require_real_mapping_manifest(mapping_manifest)
    require_confirmed_real_library_manifest(mapping_manifest)

    records: list[SampleRecord] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise ModelBuildError("数据集样本项必须为对象", {"index": index})
        if item.get("data_origin") != "real":
            raise RealDataMappingRequiredError("真实构建中不得混入非 real 样本")
        records.append(
            SampleRecord(
                sample_id=_required_text(item, "sample_id", index),
                pattern_id=_required_text(item, "pattern_id", index),
                physical_tile_id=_required_text(item, "physical_tile_id", index),
                capture_batch_id=_required_text(item, "capture_batch_id", index),
                split=_required_text(item, "split", index),
                variant=str(item.get("variant") or "normal"),
                data_origin="real",
                sha256=_required_text(item, "sha256", index),
                is_unknown=bool(item.get("is_unknown", False)),
            )
        )

    rebuilt_manifest = build_dataset_manifest(records, seed=seed)
    if canonical_hash(rebuilt_manifest) != canonical_hash(dataset_manifest):
        raise ModelBuildError("数据集 manifest 内容或 content_hash 与冻结样本不一致")

    def load_sample_rgb(record: SampleRecord) -> np.ndarray:
        payload = request.load_sample_asset(record.sample_id)
        actual_hash = hashlib.sha256(payload).hexdigest()
        if actual_hash != record.sha256:
            raise ModelBuildError(
                "样本资产 SHA-256 与冻结数据集不一致", {"sample_id": record.sample_id}
            )
        source = decode_source(payload, config.image)
        return _source_rgb(source.image, config.image.composite_background)

    package_dir = Path(output_dir)
    recognizer = TileRecognizer.build_real(
        mapping_manifest,
        config,
        model_version=request.version,
        dataset_manifest=dataset_manifest,
        image_loader=load_sample_rgb,
        allow_real=True,
    )
    manifest = recognizer.save(package_dir)
    report: dict[str, Any] = {
        "schema_version": "model-evaluation.v1",
        "status": "not_evaluated",
        "model_id": request.model_id,
        "model_version": request.version,
        "data_origin": "real",
        "synthetic_warning": None,
        "evaluation_warning": REAL_REFERENCE_EVALUATION_WARNING,
        "training": manifest.get("training", {}),
        "seed_request": request.seed,
    }
    return ModelBuildOutput(
        package_dir=package_dir,
        manifest=manifest,
        evaluation_report=report,
    )


def _dataset_seed(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 2**31 - 1:
        raise ModelBuildError("数据集 seed 必须为 [0, 2^31-1] 的整数")
    return value


def _required_text(item: dict[str, Any], key: str, index: int) -> str:
    value = item.get(key)
    if not isinstance(value, str) or not value:
        raise ModelBuildError("数据集样本项缺少必需字符串", {"index": index, "field": key})
    return value


def _source_rgb(image: Image.Image, background: tuple[int, int, int]) -> np.ndarray:
    if image.mode == "RGBA":
        base = Image.new("RGBA", image.size, tuple(background) + (255,))
        image = Image.alpha_composite(base, image)
    if image.mode != "RGB":
        image = image.convert("RGB")
    return np.asarray(image, dtype=np.uint8).copy()