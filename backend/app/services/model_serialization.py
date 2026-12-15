from typing import Any

from app.algorithms.model_package import ARRAYS_FILENAME, MODEL_SCHEMA_VERSION
from app.core.security import isoformat
from app.models import ModelVersion

SYNTHETIC_WARNING = "合成模型，不代表真实效果"


def artifact_manifest_document(manifest: dict[str, Any], manifest_hash: str) -> dict[str, Any]:
    """DB 中保留完整真实 manifest，并保留前端已有的 hash/arrays 字段。"""
    arrays_file = manifest.get("artifacts", {}).get(ARRAYS_FILENAME, {})
    return {
        "schema_version": MODEL_SCHEMA_VERSION,
        "manifest": manifest,
        "manifest_hash": manifest_hash,
        "manifest_sha256": manifest_hash,
        "npz_sha256": arrays_file.get("sha256"),
        "arrays": manifest.get("arrays", {}),
        "arrays_npz": {
            "file": ARRAYS_FILENAME,
            "sha256": arrays_file.get("sha256"),
            "bytes": arrays_file.get("bytes"),
        },
        "artifacts": manifest.get("artifacts", {}),
    }


def model_dict(record: ModelVersion) -> dict[str, Any]:
    artifact = record.artifact_manifest_json or {}
    manifest = artifact.get("manifest") if isinstance(artifact, dict) else None
    if not isinstance(manifest, dict):
        manifest = {}
    data = {
        "id": record.id,
        "version": record.version,
        "parent_model_version_id": record.parent_model_version_id,
        "status": record.status,
        "algorithm_name": record.algorithm_name,
        "algorithm_version": record.algorithm_version,
        "schema_version": record.schema_version,
        "config_version_id": record.config_version_id,
        "dataset_manifest_hash": record.dataset_manifest_hash,
        "artifact_manifest_hash": record.artifact_manifest_hash,
        "dataset_manifest": record.dataset_manifest_json,
        "dependency_manifest": record.dependency_manifest_json,
        "thresholds": record.thresholds_json,
        "seed": record.seed_json,
        "artifact_manifest": record.artifact_manifest_json,
        "class_labels": manifest.get("class_labels", []),
        "class_pattern_map": artifact.get("class_pattern_map", {}) if isinstance(artifact, dict) else {},
        "evaluation_report_asset_id": record.evaluation_report_asset_id,
        "data_origin": record.data_origin,
        "is_synthetic": record.is_synthetic,
        "is_current": record.is_current,
        "created_by": record.created_by,
        "published_by": record.published_by,
        "published_at": isoformat(record.published_at),
        "validated_at": isoformat(record.validated_at),
        "validation": record.validation_json,
        "failure_code": record.failure_code,
        "created_at": isoformat(record.created_at),
        "updated_at": isoformat(record.updated_at),
    }
    if record.is_synthetic:
        data["synthetic_warning"] = SYNTHETIC_WARNING
    return data