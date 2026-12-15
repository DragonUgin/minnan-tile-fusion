"""识别任务的只读查询投影与对外序列化函数。"""

import copy
from pathlib import PurePosixPath
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import isoformat
from app.models import (
    Asset,
    AssetVersion,
    Candidate,
    CleaningJob,
    ConfigVersion,
    IntakeDraft,
    ModelVersion,
    Pattern,
    RecognitionAttempt,
    RecognitionTask,
    Sample,
    User,
)
from app.services.assets import asset_dict
from app.services.model_serialization import SYNTHETIC_WARNING
from app.services.patterns import reference_samples_by_pattern
from app.services.text_search import attributes_of

from .constants import _ERROR_MESSAGES


def _public_json(value: Any) -> Any:
    """递归剔除内部存储路径字段，产出可对外返回的 JSON 值。"""
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            normalized = str(key).casefold()
            if normalized == "storage_key" or normalized.endswith("_storage_key"):
                continue
            if normalized in {"absolute_path", "filesystem_path"}:
                continue
            result[str(key)] = _public_json(item)
        return result
    if isinstance(value, list):
        return [_public_json(item) for item in value]
    if isinstance(value, tuple):
        return [_public_json(item) for item in value]
    return value


def _error_data(code: str) -> dict[str, Any]:
    """按错误码构造对外错误对象。"""
    return {
        "code": code,
        "message": _ERROR_MESSAGES.get(code, "识别失败，任务可重试"),
        "details": {},
    }


def _asset_content_url(asset_id: str | None) -> str | None:
    """按 asset 取图（现有授权接口），用于展示最相似样本的真实图像。"""
    return f"/api/v1/assets/{asset_id}/content" if asset_id else None


def _nearest_sample_payload(
    evidence: dict[str, Any], pattern: Pattern
) -> dict[str, Any] | None:
    """把证据中的最相似样本投影为对外载荷。"""
    nearest = evidence.get("nearest_sample")
    if not isinstance(nearest, dict) or not nearest.get("asset_id"):
        return None
    image_url = _asset_content_url(nearest.get("asset_id"))
    return {
        "sample_id": nearest.get("sample_id"),
        "asset_id": nearest.get("asset_id"),
        "archive_no": nearest.get("archive_no"),
        "site_name": nearest.get("site_name"),
        "site_code": nearest.get("site_code"),
        "original_filename": nearest.get("original_filename"),
        "variant": nearest.get("variant"),
        "distance": nearest.get("distance"),
        "distance_squared": nearest.get("distance_squared"),
        "matched_by": nearest.get("matched_by"),
        "is_exact_match": nearest.get("is_exact_match") is True,
        "image_url": image_url,
        "reference_image_url": image_url,
        "pattern_id": pattern.id,
    }


def _pattern_samples_payload(evidence: dict[str, Any]) -> list[dict[str, Any]]:
    """把证据中的图样样本列表投影为对外载荷。"""
    raw = evidence.get("pattern_samples")
    if not isinstance(raw, list):
        return []
    samples: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict) or not item.get("asset_id"):
            continue
        image_url = _asset_content_url(item.get("asset_id"))
        samples.append(
            {
                "sample_id": item.get("sample_id"),
                "asset_id": item.get("asset_id"),
                "archive_no": item.get("archive_no"),
                "site_name": item.get("site_name"),
                "site_code": item.get("site_code"),
                "original_filename": item.get("original_filename"),
                "variant": item.get("variant"),
                "distance": item.get("distance"),
                "distance_squared": item.get("distance_squared"),
                "matched_by": item.get("matched_by"),
                "image_url": image_url,
                "reference_image_url": image_url,
            }
        )
    return samples


def _candidate_dict(
    candidate: Candidate, pattern: Pattern, reference: tuple[Sample, Asset] | None = None
) -> dict[str, Any]:
    """把候选图样记录投影为对外载荷，并附带参考样本信息。"""
    evidence = _public_json(candidate.evidence_json or {})
    nearest = _nearest_sample_payload(evidence, pattern)
    if nearest is not None:
        reference_sample_id: str | None = nearest["sample_id"]
        reference_asset_id: str | None = nearest["asset_id"]
        reference_image_url: str | None = nearest["image_url"]
        reference_original_filename: str | None = nearest["original_filename"]
        reference_archive_no: str | None = nearest["archive_no"]
        reference_site_name: str | None = nearest["site_name"]
    elif reference is not None:
        sample, asset = reference
        reference_sample_id = sample.id
        reference_asset_id = asset.id
        reference_image_url = f"/api/v1/patterns/{pattern.id}/reference-image"
        reference_original_filename = (
            asset.original_filename
            or (
                PurePosixPath(sample.relative_path).name
                if sample.relative_path
                else None
            )
        )
        reference_archive_no = sample.physical_tile_id
        reference_site_name = None
    else:
        reference_sample_id = None
        reference_asset_id = None
        reference_image_url = None
        reference_original_filename = None
        reference_archive_no = None
        reference_site_name = None
    return {
        "candidate_id": candidate.id,
        "id": candidate.id,
        "attempt_id": candidate.attempt_id,
        "pattern_id": candidate.pattern_id,
        "pattern_code": pattern.code,
        "code": pattern.code,
        "pattern_name": pattern.name,
        "name": pattern.name,
        "pattern": _pattern_summary(pattern),
        "rank": candidate.rank,
        "distance": candidate.distance,
        "distance_squared": candidate.distance_squared,
        "margin": candidate.margin,
        "similarity_score": candidate.similarity_score,
        "score_semantics": "non_probability",
        "gate_passed": candidate.gate_passed,
        "evidence": evidence,
        "evidence_json": evidence,
        "created_at": isoformat(candidate.created_at),
        "reference_sample_id": reference_sample_id,
        "reference_asset_id": reference_asset_id,
        "reference_image_url": reference_image_url,
        "reference_original_filename": reference_original_filename,
        "reference_archive_no": reference_archive_no,
        "reference_site_name": reference_site_name,
        "nearest_sample": nearest,
        "pattern_samples": _pattern_samples_payload(evidence),
        "colors": attributes_of(pattern.code).get("colors") or [],
        "swatch": attributes_of(pattern.code).get("swatch") or [],
    }


def _asset_summary(asset: Asset | None) -> dict[str, Any] | None:
    """资产简要投影。"""
    if asset is None:
        return None
    data = asset_dict(asset)
    data["asset_id"] = asset.id
    data["content_sha256"] = asset.sha256
    return data


def _user_summary(user: User | None) -> dict[str, Any] | None:
    """用户简要投影。"""
    if user is None:
        return None
    return {
        "user_id": user.id,
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role,
        "status": user.status,
    }


def _pattern_summary(pattern: Pattern | None) -> dict[str, Any] | None:
    """图样简要投影。"""
    if pattern is None:
        return None
    return {
        "pattern_id": pattern.id,
        "id": pattern.id,
        "code": pattern.code,
        "name": pattern.name,
        "status": pattern.status,
    }


def _attempt_model(
    session: Session, attempt: RecognitionAttempt
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """构造 attempt 的模型与配置投影快照。"""
    creation = (attempt.diagnostics_json or {}).get("creation") or {}
    model_snapshot = copy.deepcopy(creation.get("model") or {})
    config_snapshot = copy.deepcopy(creation.get("config") or {})
    if not model_snapshot:
        record = session.get(ModelVersion, attempt.model_version_id)
        if record:
            model_snapshot = {
                "model_version_id": record.id,
                "model_version": record.version,
                "version": record.version,
                "algorithm_name": record.algorithm_name,
                "algorithm_version": record.algorithm_version,
                "schema_version": record.schema_version,
                "artifact_manifest_hash": record.artifact_manifest_hash,
                "artifact_manifest_json": _public_json(record.artifact_manifest_json or {}),
                "dataset_manifest_hash": record.dataset_manifest_hash,
                "dependency_manifest_json": _public_json(record.dependency_manifest_json or {}),
                "thresholds_json": _public_json(record.thresholds_json or {}),
                "seed_json": _public_json(record.seed_json or {}),
                "data_origin": record.data_origin,
                "is_synthetic": record.is_synthetic,
            }
    if not config_snapshot:
        config = session.get(ConfigVersion, attempt.config_version_id)
        if config:
            config_snapshot = {
                "config_version_id": config.id,
                "config_version": config.version,
                "version": config.version,
                "name": config.name,
                "schema_version": config.schema_version,
                "config_json": _public_json(config.config_json or {}),
                "config_sha256": config.sha256,
                "sha256": config.sha256,
                "status": config.status,
            }
    origin = model_snapshot.get("data_origin")
    synthetic = bool(model_snapshot.get("is_synthetic")) or origin == "synthetic"
    model = {
        "model_id": attempt.model_version_id,
        "model_version_id": attempt.model_version_id,
        "model_version": model_snapshot.get("model_version") or model_snapshot.get("version"),
        "version": model_snapshot.get("version") or model_snapshot.get("model_version"),
        "config_id": attempt.config_version_id,
        "config_version_id": attempt.config_version_id,
        "config_version": config_snapshot.get("config_version") or config_snapshot.get("version"),
        "algorithm_name": model_snapshot.get("algorithm_name"),
        "algorithm_version": model_snapshot.get("algorithm_version"),
        "schema_version": model_snapshot.get("schema_version"),
        "artifact_manifest_hash": model_snapshot.get("artifact_manifest_hash"),
        "config_sha256": config_snapshot.get("config_sha256") or config_snapshot.get("sha256"),
        "data_origin": origin,
        "is_synthetic": synthetic,
        "synthetic_warning": SYNTHETIC_WARNING if synthetic else None,
    }
    return model, _public_json(model_snapshot), _public_json(config_snapshot)


def version_dict(
    session: Session, version: AssetVersion, detail: bool = False
) -> dict[str, Any]:
    """资产版本对外投影。"""
    base = session.get(Asset, version.base_asset_id)
    derived = session.get(Asset, version.derived_asset_id) if version.derived_asset_id else None
    preview = session.get(Asset, version.preview_asset_id) if version.preview_asset_id else None
    effective = derived or base
    operations = _public_json(version.operation_chain_json or [])
    data = {
        "version_id": version.id,
        "asset_version_id": version.id,
        "id": version.id,
        "task_id": version.task_id,
        "parent_version_id": version.parent_version_id,
        "parent_asset_version_id": version.parent_version_id,
        "base_version_id": version.parent_version_id,
        "version_no": version.version_no,
        "root_version_id": version.root_version_id,
        "base_asset_id": version.base_asset_id,
        "derived_asset_id": version.derived_asset_id,
        "preview_asset_id": version.preview_asset_id,
        "asset_id": effective.id if effective else None,
        "asset": _asset_summary(effective),
        "base_asset": _asset_summary(base),
        "derived_asset": _asset_summary(derived),
        "operation_chain_json": operations,
        "operation_chain": operations,
        "operations": operations,
        "schema_version": version.schema_version,
        "content_sha256": version.content_sha256,
        "created_by": version.created_by,
        "creation_reason": version.creation_reason,
        "version_type": version.creation_reason,
        "kind": version.creation_reason,
        "created_at": isoformat(version.created_at),
    }
    if detail:
        data["preview_asset"] = _asset_summary(preview)
    return data


def attempt_dict(
    session: Session, attempt: RecognitionAttempt, detail: bool = False
) -> dict[str, Any]:
    """识别 attempt 对外投影。"""
    diagnostics = _public_json(attempt.diagnostics_json or {})
    quality = _public_json(attempt.quality_json or {})
    warnings = diagnostics.get("warnings") or quality.get("warnings") or []
    match_decision = diagnostics.get("match_decision") or {}
    candidate_rows = session.execute(
        select(Candidate, Pattern)
        .join(Pattern, Pattern.id == Candidate.pattern_id)
        .where(Candidate.attempt_id == attempt.id)
        .order_by(Candidate.rank.asc())
    ).all()
    references = reference_samples_by_pattern(
        session, {pattern.id for _, pattern in candidate_rows}
    )
    candidates = [
        _candidate_dict(candidate, pattern, references.get(pattern.id))
        for candidate, pattern in candidate_rows
    ]
    model, model_snapshot, config_snapshot = _attempt_model(session, attempt)
    data: dict[str, Any] = {
        "attempt_id": attempt.id,
        "id": attempt.id,
        "task_id": attempt.task_id,
        "parent_attempt_id": attempt.parent_attempt_id,
        "parent_id": attempt.parent_attempt_id,
        "sequence_no": attempt.sequence_no,
        "trigger_type": attempt.trigger_type,
        "input_asset_version_id": attempt.input_asset_version_id,
        "input_sha256": attempt.input_sha256,
        "model_version_id": attempt.model_version_id,
        "config_version_id": attempt.config_version_id,
        "model_version": model.get("model_version"),
        "config_version": model.get("config_version"),
        "status": attempt.status,
        "requested_by": attempt.requested_by,
        "started_at": isoformat(attempt.started_at),
        "finished_at": isoformat(attempt.finished_at),
        "duration_ms": attempt.duration_ms,
        "error_code": attempt.error_code,
        "request_id": attempt.request_id,
        "quality": quality,
        "quality_json": quality,
        "warnings": _public_json(warnings),
        "candidates": candidates,
        "match_decision": match_decision.get("decision"),
        "match_level": match_decision.get("match_level"),
        "arbitration": match_decision.get("arbitration"),
        "matched_pattern": match_decision.get("pattern"),
        "match_decision_detail": _public_json(match_decision),
        "model": model,
        "model_snapshot": model_snapshot,
        "config_snapshot": config_snapshot,
        "recognition": {
            "candidates": candidates,
            "quality": quality,
            "warnings": _public_json(warnings),
            "model": model,
        },
        "created_at": isoformat(attempt.created_at),
        "updated_at": isoformat(attempt.updated_at),
    }
    if detail:
        data["diagnostics"] = diagnostics
        data["diagnostics_json"] = diagnostics
    if attempt.error_code:
        data["error"] = _error_data(attempt.error_code)
    return data


def task_dict(session: Session, task: RecognitionTask, detail: bool = False) -> dict[str, Any]:
    """识别任务对外投影。"""
    owner = session.get(User, task.owner_user_id)
    assignee = session.get(User, task.assignee_user_id) if task.assignee_user_id else None
    final_pattern = session.get(Pattern, task.final_pattern_id) if task.final_pattern_id else None
    original = session.get(Asset, task.original_asset_id)
    version = (
        session.get(AssetVersion, task.current_asset_version_id)
        if task.current_asset_version_id
        else None
    )
    attempt = session.get(RecognitionAttempt, task.current_attempt_id) if task.current_attempt_id else None
    version_data = version_dict(session, version, detail=detail) if version else None
    attempt_data = attempt_dict(session, attempt, detail=detail) if attempt else None
    draft = session.scalar(select(IntakeDraft).where(IntakeDraft.task_id == task.id))
    current_asset = version_data.get("asset") if version_data else None
    candidates = attempt_data.get("candidates", []) if attempt_data else []
    data: dict[str, Any] = {
        "task_id": task.id,
        "id": task.id,
        "owner_user_id": task.owner_user_id,
        "owner_id": task.owner_user_id,
        "user_id": task.owner_user_id,
        "owner": _user_summary(owner),
        "assignee_user_id": task.assignee_user_id,
        "assignee_id": task.assignee_user_id,
        "assigned_reviewer_id": task.assignee_user_id,
        "reviewer_id": task.assignee_user_id,
        "assignee": _user_summary(assignee),
        "reviewer": _user_summary(assignee),
        "original_asset_id": task.original_asset_id,
        "original_asset": _asset_summary(original),
        "original_filename": original.original_filename if original else None,
        "current_asset_version_id": task.current_asset_version_id,
        "current_version_id": task.current_asset_version_id,
        "current_version": version_data,
        "current_asset_version": version_data,
        "current_asset_id": current_asset.get("asset_id") if current_asset else None,
        "current_asset": current_asset,
        "current_attempt_id": task.current_attempt_id,
        "current_attempt": attempt_data,
        "attempt": attempt_data,
        "latest_attempt": attempt_data,
        "attempt_id": attempt.id if attempt else None,
        "sequence_no": attempt.sequence_no if attempt else None,
        "candidates": candidates,
        "recognition": attempt_data.get("recognition") if attempt_data else {"candidates": []},
        "model": attempt_data.get("model", {}) if attempt_data else {},
        "quality": attempt_data.get("quality", {}) if attempt_data else {},
        "warnings": attempt_data.get("warnings", []) if attempt_data else [],
        "intake_description": task.intake_description,
        "description": task.intake_description,
        "match_decision": attempt_data.get("match_decision") if attempt_data else None,
        "match_level": attempt_data.get("match_level") if attempt_data else None,
        "arbitration": attempt_data.get("arbitration") if attempt_data else None,
        "matched_pattern": attempt_data.get("matched_pattern") if attempt_data else None,
        "intake_draft_id": draft.id if draft else None,
        "intake_draft_status": draft.status if draft else None,
        "status": task.status,
        "clean_mode": task.clean_mode,
        "clean_status": task.clean_status,
        "current_cleaning_job_id": task.current_cleaning_job_id,
        "priority": task.priority,
        "final_pattern_id": task.final_pattern_id,
        "final_pattern": _pattern_summary(final_pattern),
        "final_outcome": task.final_outcome,
        "confirmed_by": task.confirmed_by,
        "confirmed_at": isoformat(task.confirmed_at),
        "content_sha256": task.content_sha256,
        "dedup_of_task_id": task.dedup_of_task_id,
        "lock_version": task.lock_version,
        "last_error_code": task.last_error_code,
        "error_code": task.last_error_code if task.status == "FAILED" else None,
        "request_id": task.request_id,
        "created_at": isoformat(task.created_at),
        "updated_at": isoformat(task.updated_at),
        "completed_at": isoformat(task.completed_at),
        "archived_at": isoformat(task.archived_at),
    }
    if task.status == "FAILED" and task.last_error_code:
        data["error"] = _error_data(task.last_error_code)
    return data


def cleaning_job_dict(job: CleaningJob) -> dict[str, Any]:
    """清洗任务对外投影（不返回存储路径）。"""
    return {
        "job_id": job.id,
        "task_id": job.task_id,
        "profile": job.profile,
        "mode": job.mode,
        "status": job.status,
        "method": job.method,
        "input_asset_id": job.input_asset_id,
        "output_asset_id": job.output_asset_id,
        "quad": _public_json(job.quad_json or {}),
        "qc": _public_json(job.qc_json or {}),
        "locate": _public_json(job.locate_json or {}),
        "trace": _public_json(job.trace_json or {}),
        "error_code": job.error_code,
        "duration_ms": job.duration_ms,
        "created_at": isoformat(job.created_at),
        "finished_at": isoformat(job.finished_at),
    }


def _attempt_response(    session: Session, task: RecognitionTask, attempt: RecognitionAttempt
) -> dict[str, Any]:
    """以任务投影为底，合并当前 attempt 的关键字段。"""
    data = task_dict(session, task, detail=True)
    attempt_data = attempt_dict(session, attempt, detail=True)
    data.update(
        {
            "attempt_id": attempt.id,
            "sequence_no": attempt.sequence_no,
            "attempt": attempt_data,
            "latest_attempt": attempt_data,
            "current_attempt": attempt_data,
            "candidates": attempt_data["candidates"],
            "recognition": attempt_data["recognition"],
            "model": attempt_data["model"],
            "quality": attempt_data["quality"],
            "warnings": attempt_data["warnings"],
        }
    )
    return data