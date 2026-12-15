"""数据集样本记录、manifest 与实物/批次隔离检查。

train/validation/test 严格按 physical_tile_id 与 capture_batch_id 隔离；
unknown 类只出现在 validation/test（用于 FAR 标定与评估），不得进入训练。
真实数据训练入口的前置映射校验在此提供，但当前默认拒绝真实训练
（见 recognizer.TileRecognizer.build_real 门禁）。
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .dto import SYNTHETIC_ONLY_WARNING
from .errors import DatasetIsolationError, RealDataMappingRequiredError
from .model_package import canonical_hash

SPLITS = ("train", "validation", "test")


@dataclass
class SampleRecord:
    sample_id: str
    pattern_id: str
    physical_tile_id: str
    capture_batch_id: str
    split: str  # train | validation | test
    variant: str  # normal | rotated | perspective | blur_exposure | low_texture
    data_origin: str = "synthetic"
    sha256: str = ""
    is_unknown: bool = False
    image: np.ndarray | None = field(default=None, repr=False, compare=False)

    def manifest_item(self) -> dict[str, Any]:
        return {
            "sample_id": self.sample_id,
            "pattern_id": self.pattern_id,
            "physical_tile_id": self.physical_tile_id,
            "capture_batch_id": self.capture_batch_id,
            "split": self.split,
            "variant": self.variant,
            "data_origin": self.data_origin,
            "sha256": self.sha256,
            "is_unknown": self.is_unknown,
        }


def check_isolation(samples: Iterable[SampleRecord]) -> list[dict[str, Any]]:
    """返回隔离冲突列表；空列表表示通过。绝不自动修复冲突。"""
    records = list(samples)
    conflicts: list[dict[str, Any]] = []
    physical_splits: dict[str, set[str]] = {}
    batch_splits: dict[str, set[str]] = {}
    unknown_patterns: set[str] = set()
    known_patterns: set[str] = set()
    for sample in records:
        if sample.split not in SPLITS:
            conflicts.append(
                {"type": "invalid_split", "sample_id": sample.sample_id, "split": sample.split}
            )
        physical_splits.setdefault(sample.physical_tile_id, set()).add(sample.split)
        batch_splits.setdefault(sample.capture_batch_id, set()).add(sample.split)
        if sample.is_unknown:
            unknown_patterns.add(sample.pattern_id)
            if sample.split == "train":
                conflicts.append(
                    {
                        "type": "unknown_label_in_train",
                        "sample_id": sample.sample_id,
                        "pattern_id": sample.pattern_id,
                    }
                )
        else:
            known_patterns.add(sample.pattern_id)
    for physical_id, splits in sorted(physical_splits.items()):
        if len(splits) > 1:
            conflicts.append(
                {
                    "type": "physical_tile_cross_split",
                    "physical_tile_id": physical_id,
                    "splits": sorted(splits),
                }
            )
    for batch_id, splits in sorted(batch_splits.items()):
        if len(splits) > 1:
            conflicts.append(
                {
                    "type": "capture_batch_cross_split",
                    "capture_batch_id": batch_id,
                    "splits": sorted(splits),
                }
            )
    for pattern_id in sorted(unknown_patterns & known_patterns):
        conflicts.append(
            {"type": "unknown_label_also_known", "pattern_id": pattern_id}
        )
    return conflicts


def assert_isolation(samples: Iterable[SampleRecord]) -> None:
    conflicts = check_isolation(samples)
    if conflicts:
        raise DatasetIsolationError(
            "数据集实物/批次隔离或未知类约束冲突，拒绝构建", {"conflicts": conflicts}
        )


def build_dataset_manifest(
    samples: Iterable[SampleRecord],
    *,
    seed: int,
    generator_params: dict[str, Any] | None = None,
    excluded: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """生成冻结数据集 manifest（不含图像本体），content_hash 不含时间戳可复现。"""
    records = sorted(samples, key=lambda s: s.sample_id)
    items = [s.manifest_item() for s in records]
    conflicts = check_isolation(records)
    origins = {s.data_origin for s in records}
    data_origin = origins.pop() if len(origins) == 1 else "mixed"
    split_counts = {split: 0 for split in SPLITS}
    class_counts: dict[str, int] = {}
    split_class_counts: dict[str, dict[str, int]] = {split: {} for split in SPLITS}
    for sample in records:
        split_counts[sample.split] = split_counts.get(sample.split, 0) + 1
        if not sample.is_unknown:
            class_counts[sample.pattern_id] = class_counts.get(sample.pattern_id, 0) + 1
            per_split = split_class_counts[sample.split]
            per_split[sample.pattern_id] = per_split.get(sample.pattern_id, 0) + 1
    manifest: dict[str, Any] = {
        "schema_version": "tile-dataset/v1",
        "data_origin": data_origin,
        "seed": seed,
        "generator_params": generator_params or {},
        "items": items,
        "stats": {
            "n_samples": len(records),
            "split_counts": split_counts,
            "known_class_counts": class_counts,
            "known_class_count": len(class_counts),
            "unknown_class_count": len(
                {s.pattern_id for s in records if s.is_unknown}
            ),
            "split_known_class_counts": split_class_counts,
        },
        "isolation": {
            "checked": True,
            "rules": [
                "physical_tile_id 不得跨 split",
                "capture_batch_id 不得跨 split",
                "unknown 类不得进入 train，且不得与已知类重叠",
            ],
            "conflicts": conflicts,
            "passed": not conflicts,
        },
        "excluded": excluded or [],
    }
    if data_origin in ("synthetic", "mixed"):
        manifest["synthetic_warning"] = SYNTHETIC_ONLY_WARNING
    manifest["content_hash"] = canonical_hash(manifest)
    return manifest


_REAL_REQUIRED_FIELDS = (
    "sample_id",
    "pattern_id",
    "physical_tile_id",
    "capture_batch_id",
    "split",
    "source",
    "sha256",
)


def require_real_mapping_manifest(manifest: dict[str, Any] | None) -> list[dict[str, Any]]:
    """真实数据训练前置校验：必须提供明确映射 manifest 且隔离检查通过。

    仅做校验与隔离检查；当前版本真实训练仍由 build_real 门禁默认拒绝，
    不提供任何绕过门禁的参数。
    """
    if manifest is None:
        raise RealDataMappingRequiredError(
            "真实数据训练必须提供明确映射 manifest（含实物/批次/主标签/哈希）"
        )
    if manifest.get("data_origin") != "real":
        raise RealDataMappingRequiredError("真实训练映射 manifest 的 data_origin 必须为 real")
    items = manifest.get("items")
    if not isinstance(items, list) or not items:
        raise RealDataMappingRequiredError("真实映射 manifest 缺少非空 items")
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise RealDataMappingRequiredError(f"映射项[{index}] 必须为对象")
        missing = [key for key in _REAL_REQUIRED_FIELDS if not item.get(key)]
        if missing:
            raise RealDataMappingRequiredError(
                "真实映射缺少必需字段，禁止从目录名猜测标签",
                {"index": index, "missing_fields": missing},
            )
        if item["split"] not in SPLITS:
            raise RealDataMappingRequiredError(
                f"映射项[{index}] split 必须为 train/validation/test"
            )
    isolation = manifest.get("isolation") or {}
    if not isolation.get("checked") or not isolation.get("passed"):
        raise DatasetIsolationError(
            "真实映射 manifest 未通过 physical_tile_id/capture_batch_id 隔离检查",
            {"conflicts": isolation.get("conflicts", [])},
        )
    return items

REAL_MAPPING_SCHEMA_VERSION = "tile-real-mapping/v1"
_HEX64 = re.compile(r"[0-9a-fA-F]{64}")


def require_confirmed_real_library_manifest(
    manifest: dict[str, Any] | None,
) -> dict[str, Any]:
    """确认态真实参考库映射校验：schema、confirmed 与库指纹统计必须齐备。

    与 ``require_real_mapping_manifest`` 分开校验，避免改变既有字段缺失/隔离
    检查的错误类型与顺序。
    """
    if not isinstance(manifest, dict) or not manifest:
        raise RealDataMappingRequiredError("真实训练必须提供非空映射 manifest")
    if manifest.get("data_origin") != "real":
        raise RealDataMappingRequiredError("真实训练映射 manifest 的 data_origin 必须为 real")
    if manifest.get("schema_version") != REAL_MAPPING_SCHEMA_VERSION:
        raise RealDataMappingRequiredError(
            f"真实训练映射 manifest 的 schema_version 必须为 {REAL_MAPPING_SCHEMA_VERSION}"
        )
    if manifest.get("confirmed") is not True:
        raise RealDataMappingRequiredError(
            "真实训练映射 manifest 必须为 confirmed=true 的已确认版本"
        )
    library = manifest.get("library")
    if not isinstance(library, dict):
        raise RealDataMappingRequiredError("真实训练映射缺少 library 库指纹对象")
    path = library.get("path")
    if not isinstance(path, str) or not path.strip():
        raise RealDataMappingRequiredError("真实参考库 library.path 必须为非空字符串")
    sha256 = library.get("sha256")
    if not isinstance(sha256, str) or _HEX64.fullmatch(sha256) is None:
        raise RealDataMappingRequiredError(
            "真实参考库 library.sha256 必须为 64 位十六进制字符串"
        )
    stats = library.get("stats")
    if not isinstance(stats, dict):
        raise RealDataMappingRequiredError("真实参考库 library.stats 必须为对象")
    for key in ("patterns", "images", "bytes"):
        value = stats.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise RealDataMappingRequiredError(
                "真实参考库 library.stats 必须包含正整数统计项", {"field": key}
            )
    return manifest