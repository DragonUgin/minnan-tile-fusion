"""安全模型包：manifest.json + 单个 arrays.npz（allow_pickle=False）。

保存与加载双重校验：文件名、shape、dtype、finite、数组维度/总字节上限、
SHA-256（数组内容摘要 + NPZ 文件摘要）。禁止 pickle/joblib 反序列化。
哈希仅证明完整性，不单独证明来源可信；导入仍需服务端管理员权限与审计。
"""
from __future__ import annotations

import hashlib
import json
import os
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .errors import ModelArtifactError

MODEL_SCHEMA_VERSION = "tile-model/v1"
MANIFEST_FILENAME = "manifest.json"
ARRAYS_FILENAME = "arrays.npz"
MAX_ARRAY_BYTES = 32 * 1024 * 1024
MAX_TOTAL_ARRAY_BYTES = 64 * 1024 * 1024
DATA_ORIGINS = ("synthetic", "real", "mixed")


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_hash(obj: Any) -> str:
    payload = json.dumps(
        obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def array_digest(array: np.ndarray) -> str:
    """数组内容摘要：dtype + shape + C 序字节，防形状/类型歧义。"""
    arr = np.ascontiguousarray(array)
    digest = hashlib.sha256()
    digest.update(arr.dtype.str.encode("ascii"))
    digest.update(json.dumps(list(arr.shape)).encode("ascii"))
    digest.update(arr.tobytes(order="C"))
    return digest.hexdigest()


def _check_array(name: str, array: np.ndarray) -> np.ndarray:
    if not isinstance(array, np.ndarray):
        raise ModelArtifactError(f"数组 {name} 必须为 numpy.ndarray")
    if array.dtype.hasobject:
        raise ModelArtifactError(f"数组 {name} 禁止 object dtype（pickle 风险）")
    if array.ndim < 1:
        raise ModelArtifactError(f"数组 {name} 必须至少一维")
    if array.nbytes > MAX_ARRAY_BYTES:
        raise ModelArtifactError(
            f"数组 {name} 超过单数组字节上限", {"nbytes": int(array.nbytes)}
        )
    if array.dtype.kind in {"f", "c"} and not np.all(np.isfinite(array)):
        raise ModelArtifactError(f"数组 {name} 含非有限值")
    return np.ascontiguousarray(array)


def save_package(
    package_dir: str | Path, manifest: dict[str, Any], arrays: dict[str, np.ndarray]
) -> dict[str, Any]:
    """写出模型包。目录必须不存在或为空，已产出包不覆盖。"""
    directory = Path(package_dir)
    if directory.exists() and any(directory.iterdir()):
        raise ModelArtifactError("模型包目录已存在且非空，不覆盖历史包", {"dir": str(directory)})
    for key in ("schema_version", "model_version", "algorithm_version", "data_origin", "config"):
        if key not in manifest:
            raise ModelArtifactError(f"manifest 缺少必需字段: {key}")
    if manifest["schema_version"] != MODEL_SCHEMA_VERSION:
        raise ModelArtifactError("manifest schema_version 不匹配")
    if manifest["data_origin"] not in DATA_ORIGINS:
        raise ModelArtifactError("data_origin 必须为 synthetic/real/mixed")
    if not arrays:
        raise ModelArtifactError("模型包至少需要一个数组")
    directory.mkdir(parents=True, exist_ok=True)

    checked = {name: _check_array(name, arr) for name, arr in arrays.items()}
    total_bytes = sum(int(arr.nbytes) for arr in checked.values())
    if total_bytes > MAX_TOTAL_ARRAY_BYTES:
        raise ModelArtifactError("模型数组总字节超过上限", {"total_bytes": total_bytes})

    tmp_path = directory / (ARRAYS_FILENAME + ".tmp")
    final_path = directory / ARRAYS_FILENAME
    with open(tmp_path, "wb") as fh:
        np.savez_compressed(fh, **checked)
    os.replace(tmp_path, final_path)

    manifest = dict(manifest)
    manifest["arrays"] = {
        name: {
            "file": ARRAYS_FILENAME,
            "key": name,
            "shape": list(arr.shape),
            "dtype": arr.dtype.str,
            "nbytes": int(arr.nbytes),
            "sha256": array_digest(arr),
        }
        for name, arr in sorted(checked.items())
    }
    manifest["artifacts"] = {
        ARRAYS_FILENAME: {
            "sha256": sha256_file(final_path),
            "bytes": final_path.stat().st_size,
        }
    }
    manifest["array_limits"] = {
        "max_array_bytes": MAX_ARRAY_BYTES,
        "max_total_array_bytes": MAX_TOTAL_ARRAY_BYTES,
        "total_array_bytes": total_bytes,
    }
    _write_manifest(directory, manifest)
    return manifest


def _write_manifest(directory: Path, manifest: dict[str, Any]) -> None:
    tmp_path = directory / (MANIFEST_FILENAME + ".tmp")
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=2, sort_keys=True)
    os.replace(tmp_path, directory / MANIFEST_FILENAME)


@dataclass
class LoadedPackage:
    manifest: dict[str, Any]
    arrays: dict[str, np.ndarray]
    package_dir: Path

    @property
    def manifest_hash(self) -> str:
        return canonical_hash(self.manifest)


def load_package(package_dir: str | Path) -> LoadedPackage:
    directory = Path(package_dir)
    manifest_path = directory / MANIFEST_FILENAME
    arrays_path = directory / ARRAYS_FILENAME
    if not manifest_path.is_file() or not arrays_path.is_file():
        raise ModelArtifactError("模型包缺少 manifest.json 或 arrays.npz")
    try:
        with open(manifest_path, encoding="utf-8") as fh:
            manifest = json.load(fh)
    except Exception as exc:
        raise ModelArtifactError("manifest.json 解析失败") from exc
    if not isinstance(manifest, dict):
        raise ModelArtifactError("manifest.json 根节点必须为对象")
    if manifest.get("schema_version") != MODEL_SCHEMA_VERSION:
        raise ModelArtifactError("不支持的模型包 schema_version")
    if manifest.get("data_origin") not in DATA_ORIGINS:
        raise ModelArtifactError("manifest data_origin 不合法")
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, dict):
        raise ModelArtifactError("manifest 缺少 artifacts 清单")
    artifact_info = artifacts.get(ARRAYS_FILENAME, {})
    if not isinstance(artifact_info, dict):
        raise ModelArtifactError("arrays.npz artifact 声明不合法")
    expected_file_hash = artifact_info.get("sha256")
    if not expected_file_hash or sha256_file(arrays_path) != expected_file_hash:
        raise ModelArtifactError("arrays.npz 文件 SHA-256 校验失败")
    declared_file_bytes = artifact_info.get("bytes")
    if (
        isinstance(declared_file_bytes, bool)
        or not isinstance(declared_file_bytes, int)
        or declared_file_bytes != arrays_path.stat().st_size
    ):
        raise ModelArtifactError("arrays.npz 文件字节数校验失败")
    declared = manifest.get("arrays")
    if not isinstance(declared, dict) or not declared or len(declared) > 256:
        raise ModelArtifactError("manifest 未声明有效数组清单")
    if any(not isinstance(spec, dict) for spec in declared.values()):
        raise ModelArtifactError("manifest 数组声明必须为对象")
    _validate_npz_members(arrays_path, declared)
    total_bytes = 0
    arrays: dict[str, np.ndarray] = {}
    try:
        with np.load(arrays_path, allow_pickle=False, max_header_size=16_384) as npz:
            if set(npz.files) != set(declared):
                raise ModelArtifactError(
                    "NPZ 数组键与 manifest 声明不一致",
                    {"npz_keys": sorted(npz.files), "declared": sorted(declared)},
                )
            for name, spec in declared.items():
                if spec.get("file") != ARRAYS_FILENAME or spec.get("key") != name:
                    raise ModelArtifactError(f"数组 {name} 文件/键声明不合法")
                arr = npz[name]
                _check_array(name, arr)
                if list(arr.shape) != list(spec.get("shape", [])):
                    raise ModelArtifactError(f"数组 {name} shape 校验失败")
                if arr.dtype.str != spec.get("dtype"):
                    raise ModelArtifactError(f"数组 {name} dtype 校验失败")
                if int(arr.nbytes) != int(spec.get("nbytes", -1)):
                    raise ModelArtifactError(f"数组 {name} 字节数校验失败")
                if array_digest(arr) != spec.get("sha256"):
                    raise ModelArtifactError(f"数组 {name} 内容 SHA-256 校验失败")
                total_bytes += int(arr.nbytes)
                if total_bytes > MAX_TOTAL_ARRAY_BYTES:
                    raise ModelArtifactError("模型数组总字节超过上限")
                arrays[name] = np.ascontiguousarray(arr)
    except ModelArtifactError:
        raise
    except Exception as exc:
        raise ModelArtifactError(
            "NPZ 安全加载失败（allow_pickle=False）", {"reason": type(exc).__name__}
        ) from exc
    return LoadedPackage(manifest=manifest, arrays=arrays, package_dir=directory)


def _validate_npz_members(arrays_path: Path, declared: dict[str, Any]) -> None:
    """在解压前限制 ZIP 成员、声明大小和总解压大小，避免 ZIP bomb。"""
    try:
        with zipfile.ZipFile(arrays_path, "r") as archive:
            infos = archive.infolist()
            if not infos or len(infos) != len(declared) or len(infos) > 256:
                raise ModelArtifactError("NPZ 条目数量与 manifest 不一致")
            expected = {f"{name}.npy": spec for name, spec in declared.items()}
            if len(expected) != len(declared) or any(
                not isinstance(name, str) or not name or "/" in name or "\\" in name
                for name in declared
            ):
                raise ModelArtifactError("NPZ 数组键含有非法路径或重复项")
            total_uncompressed = 0
            seen: set[str] = set()
            for info in infos:
                if (
                    info.filename in seen
                    or info.is_dir()
                    or info.filename not in expected
                    or info.flag_bits & 0x1
                ):
                    raise ModelArtifactError("NPZ 包含非法、重复或加密条目")
                seen.add(info.filename)
                spec = expected[info.filename]
                declared_bytes = spec.get("nbytes")
                if (
                    isinstance(declared_bytes, bool)
                    or not isinstance(declared_bytes, int)
                    or declared_bytes < 0
                    or info.file_size <= 0
                ):
                    raise ModelArtifactError("NPZ 数组声明字节数无效")
                # NPY 头不得超过 np.load 的 16 KiB 限制。
                if info.file_size > declared_bytes + 16_384:
                    raise ModelArtifactError("NPZ 条目解压大小超过 manifest 声明")
                total_uncompressed += info.file_size
                if total_uncompressed > MAX_TOTAL_ARRAY_BYTES + len(declared) * 16_384:
                    raise ModelArtifactError("NPZ 总解压大小超过安全上限")
    except ModelArtifactError:
        raise
    except (zipfile.BadZipFile, EOFError, ValueError, TypeError, OSError) as exc:
        raise ModelArtifactError("NPZ ZIP 结构无法安全解析") from exc


def validate_semantics(manifest: dict[str, Any], arrays: dict[str, np.ndarray]) -> dict[str, Any]:
    """数组间维度/语义交叉校验，供 load 与服务端 validate 调用。"""
    required = {
        "vocabulary_centers",
        "idf",
        "pca_mean",
        "pca_components",
        "prototypes",
        "cov_basis",
        "cov_inv_eigenvalues",
        "feature_group_boundaries",
        "group_weights",
    }
    missing = sorted(required - set(arrays))
    if missing:
        raise ModelArtifactError("模型包缺少必需数组", {"missing": missing})
    centers = arrays["vocabulary_centers"]
    idf = arrays["idf"]
    if centers.ndim != 2 or idf.shape != (centers.shape[0],):
        raise ModelArtifactError("词典中心与 IDF 维度不一致")
    mean = arrays["pca_mean"]
    components = arrays["pca_components"]
    if components.ndim != 2 or mean.shape != (components.shape[1],):
        raise ModelArtifactError("PCA mean/components 维度不一致")
    prototypes = arrays["prototypes"]
    labels = manifest.get("class_labels")
    if (
        not isinstance(labels, list)
        or not labels
        or any(not isinstance(label, str) or not label for label in labels)
        or len(set(labels)) != len(labels)
    ):
        raise ModelArtifactError("manifest class_labels 缺失、重复或类型无效")
    if prototypes.shape != (len(labels), components.shape[0]):
        raise ModelArtifactError("类原型维度与 PCA/类别数不一致")
    basis = arrays["cov_basis"]
    inv = arrays["cov_inv_eigenvalues"]
    if basis.ndim != 2 or basis.shape[0] != components.shape[0]:
        raise ModelArtifactError("协方差基维度与 PCA 输出不一致")
    if inv.shape != (basis.shape[1],) or np.any(inv <= 0):
        raise ModelArtifactError("协方差逆特征值维度/正性校验失败")
    effective_rank = manifest.get("covariance", {}).get("effective_rank")
    if effective_rank != basis.shape[1]:
        raise ModelArtifactError("manifest 有效秩与协方差基不一致")
    boundaries = arrays["feature_group_boundaries"]
    if boundaries.ndim != 2 or boundaries.shape[1] != 2 or boundaries.shape[0] < 1:
        raise ModelArtifactError("特征组边界数组不合法")
    if int(boundaries[0, 0]) != 0 or int(boundaries[-1, -1]) != components.shape[1]:
        raise ModelArtifactError("特征组边界未覆盖拼接特征空间")
    if np.any(boundaries[1:, 0] != boundaries[:-1, 1]) or np.any(
        boundaries[:, 1] <= boundaries[:, 0]
    ):
        raise ModelArtifactError("特征组边界必须连续且非空")
    if arrays["group_weights"].shape != (components.shape[1],) or np.any(
        arrays["group_weights"] <= 0
    ):
        raise ModelArtifactError("组权重向量维度/正性校验失败")
    whitening = arrays.get("pca_whitening_scale")
    if whitening is not None and whitening.shape != (components.shape[0],):
        raise ModelArtifactError("PCA whitening scale 维度不一致")
    return {
        "vocabulary_size": int(centers.shape[0]),
        "descriptor_dim": int(centers.shape[1]),
        "raw_feature_dim": int(components.shape[1]),
        "projected_dim": int(components.shape[0]),
        "class_count": len(labels),
        "effective_rank": int(basis.shape[1]),
        "semantic_checks": "passed",
    }


def attach_reports(package_dir: str | Path, reports: dict[str, bytes]) -> dict[str, Any]:
    """训练产出阶段附加评估报告/数据集 manifest 受控副本并记录 hash。

    仅在模型发布前调用；已发布包由服务端按只读管理，不得再调用本函数。
    """
    directory = Path(package_dir)
    manifest_path = directory / MANIFEST_FILENAME
    with open(manifest_path, encoding="utf-8") as fh:
        manifest = json.load(fh)
    entries = dict(manifest.get("reports", {}))
    for filename, payload in reports.items():
        if Path(filename).name != filename or not filename.endswith((".json", ".csv")):
            raise ModelArtifactError("报告文件名必须为包内相对 JSON/CSV 文件")
        data = bytes(payload)
        with open(directory / filename, "wb") as fh:
            fh.write(data)
        entries[filename] = {
            "sha256": hashlib.sha256(data).hexdigest(),
            "bytes": len(data),
        }
    manifest["reports"] = entries
    _write_manifest(directory, manifest)
    return manifest