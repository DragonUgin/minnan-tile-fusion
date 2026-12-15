"""RecognitionService：短事务 + 事务外真实 TileRecognizer 运行时。"""
from __future__ import annotations

import asyncio
import hashlib
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select

from app.algorithms import color as color_channel
from app.algorithms.config import AlgorithmConfig, ThresholdConfig
from app.algorithms.dto import RecognitionResult
from app.algorithms.errors import AlgorithmError
from app.algorithms.model_package import canonical_hash
from app.algorithms.recognizer import TileRecognizer
from app.core.config import Settings, get_settings
from app.core.errors import AppError, bad_request, conflict, not_found
from app.core.security import ensure_utc, utc_now
from app.db.session import SessionLocal
from app.models import (
    Asset,
    AssetVersion,
    Candidate,
    ConfigVersion,
    IntakeDraft,
    ModelVersion,
    Pattern,
    RecognitionAttempt,
    RecognitionTask,
    User,
    new_uuid,
)
from app.services import channel_b as channel_b_adapter
from app.services.audit import AuditService
from app.services.models import resolve_class_pattern_map
from app.services.patterns import (
    all_samples_by_pattern,
    reference_samples_by_pattern,
    sample_site_code,
    sample_site_name,
)
from app.storage.formats import sha256_json
from app.storage.local import LocalStorage

_RECOGNIZING_STATUSES = {"RECOGNIZING", "RECOGNIZING_REVISION"}
_TERMINAL_ATTEMPT_STATUSES = {"succeeded", "failed", "cancelled", "superseded"}


@dataclass(frozen=True)
class _AttemptContext:
    attempt_id: str
    task_id: str
    requested_by: str
    trigger_type: str
    parent_attempt_id: str | None
    input_asset_version_id: str
    input_sha256: str
    asset_storage_key: str
    model_id: str
    model_version: str
    model_storage_key: str
    artifact_manifest_hash: str
    config_id: str
    config_snapshot: dict[str, Any]
    model_manifest: dict[str, Any]
    class_pattern_map: dict[str, dict[str, str]]
    is_revision: bool
    revision_return_status: str | None


class RecognitionService:
    def __init__(
        self,
        settings: Settings,
        storage: LocalStorage,
        audit: AuditService,
        *,
        cache_size: int = 2,
        stale_attempt_seconds: int = 3600,
    ) -> None:
        if cache_size < 1 or stale_attempt_seconds < 1:
            raise ValueError("cache_size/stale_attempt_seconds必须为正")
        self.settings = settings
        self.storage = storage
        self.audit = audit
        self.stale_attempt_seconds = stale_attempt_seconds
        self.cache_size = cache_size
        self._owner = uuid.uuid4().hex
        self._cache: OrderedDict[tuple[str, str], TileRecognizer] = OrderedDict()
        self._cache_lock = threading.RLock()
        self._projected_cache: OrderedDict[tuple[str, str], Any] = OrderedDict()
        self._projected_lock = threading.Lock()

    async def recognize(self, attempt_id: str) -> dict[str, Any]:
        """由 BoundedSingleWorker 提交；算法和文件读取均移至工作线程。"""
        return await asyncio.to_thread(self.recognize_sync, attempt_id)

    def recognize_sync(self, attempt_id: str) -> dict[str, Any]:
        started = time.perf_counter()
        context: _AttemptContext | None = None
        try:
            prepared = self._prepare(attempt_id)
            if isinstance(prepared, dict):
                return prepared
            context = prepared
            image_bytes = self.storage.read_bytes(
                context.asset_storage_key, self.settings.max_upload_bytes
            )
            if hashlib.sha256(image_bytes).hexdigest() != context.input_sha256:
                raise AppError(503, "STORAGE_INSUFFICIENT", "资产字节与冻结SHA-256不一致")
            recognizer = self._load_recognizer(context)
            if (
                recognizer.model_version != context.model_version
                or list(recognizer.class_labels) != list(context.model_manifest.get("class_labels", []))
            ):
                raise bad_request("MODEL_ARTIFACT_INVALID", "运行时模型与冻结manifest不一致")
            # 派生资产已按操作链渲染；这里只传当前冻结字节，绝不重复应用 operations。
            result = recognizer.recognize(image_bytes=image_bytes)
            return self._complete(context, recognizer, result, _duration_ms(started), image_bytes)
        except Exception as exc:
            code = _error_code(exc)
            self._record_failure(attempt_id, code, _duration_ms(started), context, exc)
            return {"attempt_id": attempt_id, "status": "failed", "error_code": code}

    def startup_recovery(self) -> dict[str, int]:
        """仅恢复过期租约/超龄排队项，不自动重试或重新入队。"""
        now = utc_now()
        with SessionLocal() as session:
            attempt_ids = list(
                session.scalars(
                    select(RecognitionAttempt.id).where(
                        RecognitionAttempt.status.in_(["queued", "running"])
                    )
                ).all()
            )
        counts = {"scanned": len(attempt_ids), "failed": 0, "cancelled": 0, "superseded": 0}
        for attempt_id in attempt_ids:
            with SessionLocal() as session:
                with session.begin():
                    attempt = session.get(RecognitionAttempt, attempt_id)
                    if attempt is None or attempt.status not in {"queued", "running"}:
                        continue
                    if not self._expired(attempt, now):
                        continue
                    task = session.get(RecognitionTask, attempt.task_id)
                    if task is None:
                        continue
                    previous_task_status = task.status
                    if task.current_attempt_id != attempt.id:
                        target_status = "superseded"
                    elif task.status in {"CANCELLED", "ARCHIVED"}:
                        target_status = "cancelled"
                    else:
                        target_status = "failed"
                    attempt.status = target_status
                    attempt.finished_at = now
                    attempt.duration_ms = _elapsed_since(attempt.started_at or attempt.created_at, now)
                    attempt.lease_expires_at = None
                    attempt.running_owner = None
                    attempt.error_code = "INTERNAL_ERROR" if target_status == "failed" else None
                    diagnostics = dict(attempt.diagnostics_json or {})
                    recognition_context = dict(diagnostics.get("recognition_context") or {})
                    recognition_context.update(
                        {
                            "status": target_status,
                            "reason": "startup_recovery",
                            "trigger_type": attempt.trigger_type,
                            "parent_attempt_id": attempt.parent_attempt_id,
                            "automatic_retry": False,
                            "retry_required": target_status == "failed",
                            "recovered_at": now.isoformat(),
                        }
                    )
                    diagnostics["recognition_context"] = recognition_context
                    attempt.diagnostics_json = diagnostics
                    if target_status == "failed":
                        task.status = "FAILED"
                        task.last_error_code = "INTERNAL_ERROR"
                        task.lock_version += 1
                        counts["failed"] += 1
                    else:
                        counts[target_status] += 1
                    self.audit.record(
                        session,
                        session.get(User, attempt.requested_by),
                        "recognition.startup_recovery",
                        "recognition_attempt",
                        attempt.id,
                        result="failure" if target_status == "failed" else "success",
                        error_code="INTERNAL_ERROR" if target_status == "failed" else None,
                        details={
                            "task_id": task.id,
                            "from_task_status": previous_task_status,
                            "to_task_status": task.status,
                            "attempt_status": target_status,
                            "automatic_retry": False,
                        },
                    )
        return counts

    def _prepare(self, attempt_id: str) -> _AttemptContext | dict[str, Any]:
        with SessionLocal() as session:
            with session.begin():
                attempt = session.get(RecognitionAttempt, attempt_id)
                if attempt is None:
                    raise not_found("识别attempt")
                if attempt.status in _TERMINAL_ATTEMPT_STATUSES:
                    return {
                        "attempt_id": attempt.id,
                        "task_id": attempt.task_id,
                        "status": attempt.status,
                        "error_code": attempt.error_code,
                    }
                task = session.get(RecognitionTask, attempt.task_id)
                if task is None:
                    raise conflict("TASK_STATE_CONFLICT", "识别任务不存在")
                if task.status in {"CANCELLED", "ARCHIVED"}:
                    now = utc_now()
                    attempt.status = "cancelled"
                    attempt.finished_at = now
                    attempt.lease_expires_at = None
                    attempt.running_owner = None
                    self.audit.record(
                        session,
                        session.get(User, attempt.requested_by),
                        "recognition.cancelled",
                        "recognition_attempt",
                        attempt.id,
                        details={"task_id": task.id},
                    )
                    return {"attempt_id": attempt.id, "task_id": task.id, "status": "cancelled"}
                if (
                    attempt.status not in {"queued", "running"}
                    or task.status not in _RECOGNIZING_STATUSES
                    or task.current_attempt_id != attempt.id
                ):
                    raise conflict("TASK_STATE_CONFLICT", "attempt或任务当前状态不允许识别")
                if attempt.status == "running" and attempt.running_owner not in {None, self._owner}:
                    raise conflict("TASK_STATE_CONFLICT", "attempt已由其他运行持有者执行")

                model = session.get(ModelVersion, attempt.model_version_id)
                if (
                    model is None
                    or model.status != "published"
                    or not model.model_storage_key
                    or not model.artifact_manifest_hash
                ):
                    raise conflict("MODEL_NOT_PUBLISHED", "attempt引用的模型未发布或模型包不可用")
                if model.config_version_id != attempt.config_version_id:
                    raise bad_request("MODEL_ARTIFACT_INVALID", "attempt模型与配置固化引用不一致")
                config = session.get(ConfigVersion, attempt.config_version_id)
                if config is None:
                    raise bad_request("MODEL_ARTIFACT_INVALID", "attempt配置快照不可用")
                version = session.get(AssetVersion, attempt.input_asset_version_id)
                if version is None or version.task_id != task.id:
                    raise conflict("TASK_STATE_CONFLICT", "attempt输入资产版本无效")
                asset_id = version.derived_asset_id or version.base_asset_id
                asset = session.get(Asset, asset_id)
                if asset is None or asset.status != "active":
                    raise AppError(503, "STORAGE_INSUFFICIENT", "attempt输入资产不可用")
                if (
                    attempt.input_sha256 != version.content_sha256
                    or asset.sha256 != attempt.input_sha256
                ):
                    raise conflict("TASK_STATE_CONFLICT", "attempt输入资产冻结哈希不一致")

                artifact = model.artifact_manifest_json or {}
                manifest = artifact.get("manifest")
                if not isinstance(manifest, dict):
                    raise bad_request("MODEL_ARTIFACT_INVALID", "模型缺少完整manifest快照")
                stored_map = artifact.get("class_pattern_map")
                if not isinstance(stored_map, dict) or not stored_map:
                    raise bad_request("MODEL_ARTIFACT_INVALID", "发布模型缺少class_pattern_map")
                try:
                    if canonical_hash(manifest) != model.artifact_manifest_hash:
                        raise bad_request("MODEL_ARTIFACT_INVALID", "数据库manifest快照hash不一致")
                except AppError:
                    raise
                except Exception as exc:
                    raise bad_request("MODEL_ARTIFACT_INVALID", "数据库manifest快照无法规范化") from exc
                fresh_map = resolve_class_pattern_map(session, manifest.get("class_labels"))
                if set(stored_map) != set(fresh_map):
                    raise bad_request("MODEL_ARTIFACT_INVALID", "发布映射与class_labels不一致")
                for label, mapping in fresh_map.items():
                    stored_mapping = stored_map.get(label)
                    if not isinstance(stored_mapping, dict) or stored_mapping.get("pattern_id") != mapping["pattern_id"]:
                        raise bad_request("MODEL_ARTIFACT_INVALID", "发布映射与当前Pattern不一致")
                try:
                    AlgorithmConfig.from_dict(config.config_json)
                    if sha256_json(config.config_json) != sha256_json(manifest.get("config")):
                        raise bad_request("MODEL_ARTIFACT_INVALID", "模型与attempt配置快照不一致")
                except AppError as exc:
                    if exc.code == "MODEL_ARTIFACT_INVALID":
                        raise
                    raise bad_request("MODEL_ARTIFACT_INVALID", "模型或配置快照无法规范化") from exc
                except AlgorithmError as exc:
                    raise bad_request("MODEL_ARTIFACT_INVALID", "配置快照未通过AlgorithmConfig校验") from exc

                creation = (attempt.diagnostics_json or {}).get("creation") or {}
                if not isinstance(creation, dict):
                    creation = {}
                frozen_return_status = creation.get("revision_return_status")
                if frozen_return_status not in {"REVIEWING", "REVIEW_QUEUED"}:
                    frozen_return_status = None
                is_revision = bool(
                    task.status == "RECOGNIZING_REVISION"
                    or attempt.trigger_type == "explicit_reidentify"
                    or frozen_return_status is not None
                )

                now = utc_now()
                if attempt.status == "queued" or attempt.started_at is None:
                    attempt.started_at = now
                attempt.status = "running"
                attempt.running_owner = self._owner
                attempt.lease_expires_at = now + timedelta(seconds=self.stale_attempt_seconds)
                attempt.error_code = None
                context = _AttemptContext(
                    attempt_id=attempt.id,
                    task_id=task.id,
                    requested_by=attempt.requested_by,
                    trigger_type=attempt.trigger_type,
                    parent_attempt_id=attempt.parent_attempt_id,
                    input_asset_version_id=version.id,
                    input_sha256=attempt.input_sha256,
                    asset_storage_key=asset.storage_key,
                    model_id=model.id,
                    model_version=model.version,
                    model_storage_key=model.model_storage_key,
                    artifact_manifest_hash=model.artifact_manifest_hash,
                    config_id=config.id,
                    config_snapshot=config.config_json,
                    model_manifest=manifest,
                    class_pattern_map=fresh_map,
                    is_revision=is_revision,
                    revision_return_status=frozen_return_status,
                )
                self.audit.record(
                    session,
                    session.get(User, attempt.requested_by),
                    "recognition.started",
                    "recognition_attempt",
                    attempt.id,
                    details={"task_id": task.id, "task_status": task.status},
                )
                return context

    def _load_recognizer(self, context: _AttemptContext) -> TileRecognizer:
        key = (context.model_id, context.artifact_manifest_hash)
        with self._cache_lock:
            cached = self._cache.get(key)
            if cached is not None:
                self._cache.move_to_end(key)
                return cached
            try:
                package_dir = self.storage.model_directory_path(context.model_storage_key)
                recognizer = TileRecognizer.load(package_dir)
                if canonical_hash(recognizer.manifest) != context.artifact_manifest_hash:
                    raise bad_request("MODEL_ARTIFACT_INVALID", "运行时manifest hash与发布记录不一致")
                self._cache[key] = recognizer
                self._cache.move_to_end(key)
                while len(self._cache) > self.cache_size:
                    self._cache.popitem(last=False)
                return recognizer
            except Exception as exc:
                if isinstance(exc, AppError) and exc.code == "MODEL_ARTIFACT_INVALID":
                    raise
                raise bad_request("MODEL_ARTIFACT_INVALID", "发布模型目录包无法安全加载") from exc

    def _attach_color_scores(
        self, context: _AttemptContext, candidate_rows: list[dict[str, Any]]
    ) -> None:
        """颜色辅助分：仅写入候选 evidence，不改变排序与 gate 判定。"""
        if not candidate_rows:
            return
        try:
            with SessionLocal() as session:
                references = reference_samples_by_pattern(
                    session, [row["pattern_id"] for row in candidate_rows]
                )
                if not references:
                    return
                primary_bytes = self.storage.read_bytes(
                    context.asset_storage_key, self.settings.max_upload_bytes
                )
                primary = color_channel.descriptors(
                    color_channel.rgb_from_bytes(primary_bytes)
                )
                for row in candidate_rows:
                    reference = references.get(row["pattern_id"])
                    if reference is None:
                        continue
                    _, asset = reference
                    try:
                        candidate_bytes = self.storage.read_bytes(
                            asset.storage_key, self.settings.max_upload_bytes
                        )
                        candidate = color_channel.descriptors(
                            color_channel.rgb_from_bytes(candidate_bytes)
                        )
                        similarity = color_channel.similarity_from_descriptors(
                            primary, candidate
                        )
                    except Exception:  # noqa: S112 - 单个参考图损坏时跳过，不影响整体候选排序
                        continue
                    row["evidence_json"]["color_similarity"] = round(similarity, 6)
                    row["evidence_json"]["color_channel"] = color_channel.CHANNEL_VERSION
        except Exception:
            return

    def _projected_for_asset(
        self, recognizer: TileRecognizer, asset_sha256: str, storage_key: str
    ) -> Any | None:
        """读取并缓存样本 asset 的投影向量；读取/编码失败返回 None。"""
        key = (recognizer.model_version, asset_sha256)
        with self._projected_lock:
            cached = self._projected_cache.get(key)
            if cached is not None:
                self._projected_cache.move_to_end(key)
                return cached
        try:
            data = self.storage.read_bytes(storage_key, self.settings.max_upload_bytes)
            vector = recognizer.encode_projected(data)
        except Exception:
            return None
        if vector is None:
            return None
        with self._projected_lock:
            self._projected_cache[key] = vector
            self._projected_cache.move_to_end(key)
            while len(self._projected_cache) > 256:
                self._projected_cache.popitem(last=False)
        return vector

    def _attach_nearest_samples(
        self,
        context: _AttemptContext,
        recognizer: TileRecognizer,
        candidate_rows: list[dict[str, Any]],
    ) -> None:
        """写入每个候选的该款全部样本，并为 Top-1 计算最相似样本。

        查询图 sha256 命中库内样本时直接记距离 0；否则用同一投影空间中的
        加权马氏 d² 逐一比较（仅 Top-1 计算，控制新增耗时）。任何失败都
        静默回退到既有按款参考图行为。
        """
        rows = [row for row in candidate_rows if row.get("pattern_id")]
        if not rows:
            return
        try:
            with SessionLocal() as session:
                grouped = all_samples_by_pattern(
                    session, [row["pattern_id"] for row in rows]
                )
                for row in rows:
                    samples = grouped.get(str(row["pattern_id"])) or []
                    if not samples:
                        continue
                    entries = [
                        {
                            "sample_id": sample.id,
                            "asset_id": asset.id,
                            "archive_no": sample.physical_tile_id,
                            "site_name": sample_site_name(sample),
                            "site_code": sample_site_code(sample),
                            "original_filename": asset.original_filename,
                            "variant": sample.variant,
                            "distance": None,
                            "distance_squared": None,
                            "matched_by": None,
                        }
                        for sample, asset in samples
                    ]
                    row["evidence_json"]["pattern_samples"] = entries
                    if row.get("rank") != 1:
                        continue
                    query_vector: Any | None = None
                    query_attempted = False
                    nearest: dict[str, Any] | None = None
                    nearest_key: float | None = None
                    for entry, (_, asset) in zip(entries, samples, strict=True):
                        if asset.sha256 == context.input_sha256:
                            distance_squared: float | None = 0.0
                            entry["matched_by"] = "sha256"
                        else:
                            if not query_attempted:
                                query_attempted = True
                                try:
                                    query_bytes = self.storage.read_bytes(
                                        context.asset_storage_key,
                                        self.settings.max_upload_bytes,
                                    )
                                    query_vector = recognizer.encode_projected(query_bytes)
                                except Exception:
                                    query_vector = None
                            sample_vector = (
                                self._projected_for_asset(
                                    recognizer, asset.sha256, asset.storage_key
                                )
                                if query_vector is not None
                                else None
                            )
                            if query_vector is None or sample_vector is None:
                                distance_squared = None
                            else:
                                try:
                                    distance_squared = recognizer.projected_distance_squared(
                                        query_vector, sample_vector
                                    )
                                    entry["matched_by"] = "feature"
                                except Exception:
                                    distance_squared = None
                        if distance_squared is None:
                            continue
                        entry["distance_squared"] = round(float(distance_squared), 6)
                        entry["distance"] = round(float(distance_squared) ** 0.5, 6)
                        if nearest_key is None or distance_squared < nearest_key:
                            nearest_key = float(distance_squared)
                            nearest = dict(entry)
                    if nearest is not None:
                        nearest["is_exact_match"] = nearest.get("matched_by") == "sha256"
                        row["evidence_json"]["nearest_sample"] = nearest
        except Exception:
            return

    def _complete(
        self,
        context: _AttemptContext,
        recognizer: TileRecognizer,
        result: RecognitionResult,
        duration_ms: int,
        image_bytes: bytes,
    ) -> dict[str, Any]:
        candidate_rows: list[dict[str, Any]] = []
        for candidate in result.candidates:
            mapping = context.class_pattern_map.get(candidate.pattern_id)
            if mapping is None:
                raise bad_request(
                    "MODEL_ARTIFACT_INVALID",
                    "算法候选包含未映射class_label，不能跳过",
                    {"class_label": candidate.pattern_id},
                )
            evidence = dict(candidate.evidence)
            evidence.update(
                {
                    "model_class_label": candidate.pattern_id,
                    "pattern_code": mapping["pattern_code"],
                    "model_version": candidate.model_version,
                    "config_version": candidate.config_version,
                    "score_semantics": candidate.score_semantics,
                }
            )
            candidate_rows.append(
                {
                    "pattern_id": mapping["pattern_id"],
                    "rank": candidate.rank,
                    "distance": candidate.distance,
                    "distance_squared": candidate.distance_squared,
                    "margin": candidate.margin,
                    "similarity_score": candidate.similarity_score,
                    "gate_passed": candidate.gate_passed,
                    "evidence_json": evidence,
                }
            )
        self._attach_color_scores(context, candidate_rows)
        self._attach_nearest_samples(context, recognizer, candidate_rows)
        # 第二通道：结构指纹（识别层B）。失败只降级，不影响主通道。
        channel_b_result = channel_b_adapter.identify(image_bytes)
        diagnostics = dict(result.diagnostics)
        diagnostics.update(
            {
                "warnings": [warning.to_dict() for warning in result.warnings],
                "model_manifest": recognizer.manifest,
                "model": {
                    "id": context.model_id,
                    "version": context.model_version,
                    "artifact_manifest_hash": context.artifact_manifest_hash,
                    "algorithm_version": recognizer.manifest.get("algorithm_version"),
                    "data_origin": result.data_origin,
                },
                "config_snapshot": context.config_snapshot,
                "config": {"id": context.config_id, "sha256": sha256_json(context.config_snapshot)},
                "recognition_result": {
                    "status": result.status,
                    "synthetic_warning": result.synthetic_warning,
                },
            }
        )
        with SessionLocal() as session:
            with session.begin():
                attempt = session.get(RecognitionAttempt, context.attempt_id)
                task = session.get(RecognitionTask, context.task_id) if attempt else None
                if (
                    attempt is None
                    or task is None
                    or attempt.status != "running"
                    or attempt.running_owner != self._owner
                    or task.current_attempt_id != attempt.id
                ):
                    return {
                        "attempt_id": context.attempt_id,
                        "task_id": context.task_id,
                        "status": "superseded",
                        "candidate_count": 0,
                    }
                now = utc_now()
                if task.status in {"CANCELLED", "ARCHIVED"} or task.status not in _RECOGNIZING_STATUSES:
                    attempt.status = "cancelled" if task.status in {"CANCELLED", "ARCHIVED"} else "superseded"
                    attempt.finished_at = now
                    attempt.duration_ms = duration_ms
                    attempt.lease_expires_at = None
                    attempt.running_owner = None
                    return {
                        "attempt_id": attempt.id,
                        "task_id": task.id,
                        "status": attempt.status,
                        "candidate_count": 0,
                    }
                session.execute(delete(Candidate).where(Candidate.attempt_id == attempt.id))
                for row in candidate_rows:
                    session.add(Candidate(attempt_id=attempt.id, **row))
                decision, matched_pattern, assessment = _decide_match(
                    session, candidate_rows, recognizer.thresholds
                )
                match_level = _decide_match_level(
                    session, decision, matched_pattern, candidate_rows
                )
                fusion = channel_b_adapter.fuse(
                    decision == "DB_HIT",
                    (matched_pattern or {}).get("code"),
                    channel_b_result,
                )
                # 任一路点头即命中（2026-12-02 由"两路都点头"放宽）：
                # 只有一路支持时仍给结果，但标"请确认"、且不新建入库草稿。
                if fusion["hit"] and not fusion["agreement"]:
                    if fusion.get("colorway_unresolved") and matched_pattern is None:
                        resolved, ambiguous = _resolve_pattern_by_kuan(
                            session, fusion.get("channel_b_kuan")
                        )
                        if resolved is not None:
                            matched_pattern = resolved
                            if ambiguous:
                                resolved_reason = (
                                    "该款有多个配色，已按档号顺序取第一个，请核对配色。"
                                )
                            else:
                                resolved_reason = ""
                        else:
                            resolved_reason = "该款在档案库中找不到 active 档号。"
                    else:
                        resolved_reason = ""
                    if matched_pattern is not None:
                        decision = "DB_HIT"
                        assessment = {
                            "level": "candidate",
                            "reason": (
                                channel_b_adapter.fusion_reason(fusion, channel_b_result)
                                + ((" " + resolved_reason) if resolved_reason else "")
                            ),
                            "boundary": assessment.get("boundary"),
                            "needs_confirm": True,
                        }
                    else:
                        # 命中但没有可挂靠档号（库与索引不同步）→ 仍走候选，不建草稿
                        decision = "DB_MISS"
                        assessment = {
                            "level": "candidate",
                            "reason": (
                                channel_b_adapter.fusion_reason(fusion, channel_b_result)
                                + ((" " + resolved_reason) if resolved_reason else "")
                            ),
                            "boundary": assessment.get("boundary"),
                            "needs_confirm": True,
                        }
                elif not fusion["hit"]:
                    decision = "DB_MISS"
                    matched_pattern = None
                colorway = _decide_colorway(session, candidate_rows)
                draft, draft_created = _sync_intake_draft(session, task, attempt, decision)
                if draft_created and draft is not None:
                    self.audit.record(
                        session,
                        session.get(User, context.requested_by),
                        "intake_drafts.create",
                        "intake_draft",
                        draft.id,
                        details={"task_id": task.id, "decision": decision},
                    )
                existing = dict(attempt.diagnostics_json or {})
                existing.update(diagnostics)
                existing["match_decision"] = {
                    "decision": decision,
                    "level": assessment.get("level"),
                    "reason": assessment.get("reason"),
                    "pattern": matched_pattern,
                    "match_level": match_level,
                    "arbitration": {
                        "winner": (matched_pattern or {}).get("code"),
                        "reason": assessment.get("reason"),
                        "channel_a_passed": decision == "DB_HIT",
                        "channel_b_match": bool(channel_b_result.get("decision")),
                    },
                    "draft_id": draft.id if draft is not None else None,
                    "threshold_source": "gate_passed",
                    "boundary": assessment.get("boundary"),
                    "colorway": colorway,
                    "channel_b": channel_b_result,
                    "fusion": fusion,
                }
                recognition_context = dict(existing.get("recognition_context") or {})
                recognition_context.update(
                    {
                        "status": "succeeded",
                        "trigger_type": context.trigger_type,
                        "parent_attempt_id": context.parent_attempt_id,
                        "input_asset_version_id": context.input_asset_version_id,
                    }
                )
                existing["recognition_context"] = recognition_context
                attempt.diagnostics_json = existing
                attempt.quality_json = result.quality.to_dict()
                attempt.status = "succeeded"
                attempt.finished_at = now
                attempt.duration_ms = duration_ms
                attempt.error_code = None
                attempt.lease_expires_at = None
                attempt.running_owner = None

                task_status = "REVIEW_QUEUED"
                if context.is_revision:
                    desired_status = context.revision_return_status or "REVIEW_QUEUED"
                    if desired_status == "REVIEWING" and task.assignee_user_id:
                        assignee = session.get(User, task.assignee_user_id)
                        if assignee and assignee.status == "active" and assignee.role == "reviewer":
                            task_status = "REVIEWING"
                previous_status = task.status
                task.status = task_status
                task.last_error_code = None
                task.lock_version += 1
                self.audit.record(
                    session,
                    session.get(User, context.requested_by),
                    "recognition.succeeded",
                    "recognition_attempt",
                    attempt.id,
                    details={
                        "task_id": task.id,
                        "from_task_status": previous_status,
                        "to_task_status": task_status,
                        "candidate_count": len(candidate_rows),
                        "gate_auto_completed": False,
                        "match_decision": decision,
                    },
                )
                return {
                    "attempt_id": attempt.id,
                    "task_id": task.id,
                    "status": "succeeded",
                    "task_status": task_status,
                    "candidate_count": len(candidate_rows),
                    "match_decision": decision,
                    "duration_ms": duration_ms,
                }

    def _record_failure(
        self,
        attempt_id: str,
        code: str,
        duration_ms: int,
        context: _AttemptContext | None,
        exc: Exception,
    ) -> None:
        with SessionLocal() as session:
            with session.begin():
                attempt = session.get(RecognitionAttempt, attempt_id)
                if attempt is None or attempt.status in _TERMINAL_ATTEMPT_STATUSES:
                    return
                task = session.get(RecognitionTask, attempt.task_id)
                if task is None:
                    return
                if task.current_attempt_id != attempt.id:
                    target_status = "superseded"
                elif task.status in {"CANCELLED", "ARCHIVED"}:
                    target_status = "cancelled"
                else:
                    target_status = "failed"
                model = session.get(ModelVersion, attempt.model_version_id)
                config = session.get(ConfigVersion, attempt.config_version_id)
                manifest = context.model_manifest if context else _model_manifest(model)
                config_snapshot = context.config_snapshot if context else (config.config_json if config else {})
                diagnostics = dict(attempt.diagnostics_json or {})
                diagnostics.update(
                    {
                        "warnings": diagnostics.get("warnings", []),
                        "model_manifest": manifest,
                        "model": {
                            "id": attempt.model_version_id,
                            "version": context.model_version if context else (model.version if model else None),
                            "artifact_manifest_hash": (
                                context.artifact_manifest_hash
                                if context
                                else (model.artifact_manifest_hash if model else None)
                            ),
                        },
                        "config_snapshot": config_snapshot,
                        "config": {"id": attempt.config_version_id},
                        "error": {"code": code, "type": type(exc).__name__},
                    }
                )
                recognition_context = dict(diagnostics.get("recognition_context") or {})
                recognition_context.update(
                    {
                        "status": target_status,
                        "trigger_type": attempt.trigger_type,
                        "parent_attempt_id": attempt.parent_attempt_id,
                        "input_asset_version_id": attempt.input_asset_version_id,
                        "automatic_retry": False,
                        "retry_required": target_status == "failed",
                    }
                )
                diagnostics["recognition_context"] = recognition_context
                attempt.diagnostics_json = diagnostics
                now = utc_now()
                previous_task_status = task.status
                attempt.status = target_status
                attempt.finished_at = now
                attempt.duration_ms = duration_ms
                attempt.error_code = code if target_status == "failed" else None
                attempt.lease_expires_at = None
                attempt.running_owner = None
                if target_status == "failed":
                    task.status = "FAILED"
                    task.last_error_code = code
                    task.lock_version += 1
                self.audit.record(
                    session,
                    session.get(User, attempt.requested_by),
                    "recognition.failed",
                    "recognition_attempt",
                    attempt.id,
                    result="failure" if target_status == "failed" else "success",
                    error_code=code if target_status == "failed" else None,
                    details={
                        "task_id": task.id,
                        "from_task_status": previous_task_status,
                        "to_task_status": task.status,
                        "attempt_status": target_status,
                    },
                )

    def _expired(self, attempt: RecognitionAttempt, now: datetime) -> bool:
        if attempt.lease_expires_at is not None:
            return ensure_utc(attempt.lease_expires_at) <= now
        reference = attempt.started_at if attempt.status == "running" else attempt.created_at
        reference = reference or attempt.updated_at
        return ensure_utc(reference) <= now - timedelta(seconds=self.stale_attempt_seconds)


#: 候补边界倍数：超过 gate 阈值但仍可能属于库内的距离上限。
#: library-self/v2 标定中库外探针最小 d1 约为 tau_distance 的 1.53 倍，
#: 因此 1.5 倍以内宁可列为候选交人工确认，也不直接判新纹样。
NEAR_MISS_RATIO = 1.5
#: 同款多配色时，查询图与两个配色的颜色相似度差距达到该值才倾向判定为同一配色。
COLORWAY_SAME_GAP = 0.05


def _match_boundary(tau_distance: float | None, tau_margin: float | None) -> dict[str, Any]:
    near_miss = round(float(tau_distance) * NEAR_MISS_RATIO, 6) if tau_distance is not None else None
    return {
        "tau_distance": tau_distance,
        "tau_margin": tau_margin,
        "near_miss_distance": near_miss,
        "source": (
            "gate_passed + 1.5×tau_distance 启发式；库外探针最小 d1 约为 1.53×tau"
            "（库内自检索标定，不构成泛化结论）"
        ),
    }


def _assess_match(
    candidate_rows: list[dict[str, Any]],
    matched_pattern: dict[str, Any] | None,
    boundary: dict[str, Any],
) -> dict[str, Any]:
    """把二值 gate 扩展为 match / candidate / novel 三态，仅用于展示与人工分流。"""
    if not candidate_rows:
        return {"level": "novel", "reason": "未产生候选，判为新纹样。", "boundary": boundary}
    top = candidate_rows[0]
    distance = float(top.get("distance") or 0.0)
    tau_distance = boundary.get("tau_distance")
    tau_margin = boundary.get("tau_margin")
    near_miss = boundary.get("near_miss_distance")
    if matched_pattern is not None:
        threshold = f"{float(tau_distance):.2f}" if tau_distance is not None else "未设置"
        return {
            "level": "match",
            "reason": (
                f"Top-1 距离 {distance:.2f} 低于阈值 {threshold}，判为命中；"
                "距离不是概率，仍需人工确认。"
            ),
            "boundary": boundary,
        }
    if near_miss is not None and distance <= float(near_miss):
        margin = top.get("margin")
        threshold = f"{float(tau_distance):.2f}" if tau_distance is not None else "未设置"
        if (
            tau_distance is not None
            and distance <= float(tau_distance)
            and margin is not None
            and tau_margin is not None
            and float(margin) < float(tau_margin)
        ):
            reason = (
                f"Top-1 距离 {distance:.2f} 在阈值内，但与次优间隔 {float(margin):.2f} "
                f"小于要求的 {float(tau_margin):.2f}，列为候选项，需人工确认。"
            )
        elif tau_distance is not None and distance <= float(tau_distance):
            if top.get("gate_passed"):
                reason = (
                    f"Top-1 距离 {distance:.2f} 在阈值 {threshold} 内，但对应纹样当前不可展示"
                    "（未激活或已删除），列为候选项，需人工确认。"
                )
            else:
                reason = (
                    f"Top-1 距离 {distance:.2f} 在阈值 {threshold} 内，但未通过质量/配色门控，"
                    "列为候选项，需人工确认。"
                )
        else:
            reason = (
                f"Top-1 距离 {distance:.2f} 高于阈值 {threshold}，"
                f"但低于候补边界 {float(near_miss):.2f}，列为候选项，需人工确认。"
            )
        return {"level": "candidate", "reason": reason, "boundary": boundary}
    if near_miss is not None:
        reason = f"Top-1 距离 {distance:.2f} 超过候补边界 {float(near_miss):.2f}，判为新纹样。"
    else:
        reason = f"Top-1 距离 {distance:.2f} 未通过阈值，判为新纹样。"
    return {"level": "novel", "reason": reason, "boundary": boundary}


def _decide_colorway(
    session: Any, candidate_rows: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """配色三态：single（库内单配色）/ same（倾向某一配色）/ uncertain（需人工确认）。

    只在同款存在多个配色时给出倾向，不把颜色相似度当作最终结论。
    """
    if not candidate_rows:
        return None
    top_code = str((candidate_rows[0].get("evidence_json") or {}).get("pattern_code") or "")
    if not top_code:
        return None
    kuan = top_code.split("-")[0]
    codes = session.scalars(
        select(Pattern.code).where(
            Pattern.code.like(f"{kuan}-%"),
            Pattern.status == "active",
            Pattern.deleted_at.is_(None),
        )
    ).all()
    colorways = len(codes)
    if colorways == 0:
        return {
            "status": "single",
            "colorways": 0,
            "note": "库内未找到该款其它配色记录。",
        }
    if colorways == 1:
        return {"status": "single", "colorways": 1, "note": "库内该款只有 1 个配色。"}
    siblings: list[tuple[str, float]] = []
    for row in candidate_rows:
        evidence = row.get("evidence_json") or {}
        code = str(evidence.get("pattern_code") or "")
        if code.split("-")[0] != kuan:
            continue
        similarity = evidence.get("color_similarity")
        if similarity is None:
            continue
        siblings.append((code, float(similarity)))
    if len(siblings) < 2:
        return {
            "status": "uncertain",
            "colorways": colorways,
            "note": f"库内该款有 {colorways} 个配色，但候选内只出现 1 个，配色无法自动判定。",
        }
    siblings.sort(key=lambda item: item[1], reverse=True)
    best_code, best_similarity = siblings[0]
    second_code, second_similarity = siblings[1]
    detail = {
        "colorways": colorways,
        "top_code": best_code,
        "top_color_similarity": round(best_similarity, 4),
        "sibling_code": second_code,
        "sibling_color_similarity": round(second_similarity, 4),
    }
    if best_similarity - second_similarity >= COLORWAY_SAME_GAP:
        return {
            "status": "same",
            **detail,
            "note": (
                f"查询图与 {best_code} 的配色相似度 {best_similarity:.2f}，"
                f"比同款 {second_code}（{second_similarity:.2f}）更接近，倾向 {best_code}。"
            ),
        }
    return {
        "status": "uncertain",
        **detail,
        "note": (
            f"查询图与 {best_code}（{best_similarity:.2f}）和 {second_code}"
            f"（{second_similarity:.2f}）都接近，配色需人工确认。"
        ),
    }


def _resolve_pattern_by_kuan(
    session: Any, kuan: str | None
) -> tuple[dict[str, Any] | None, bool]:
    """把"只有款号"的通道 B 结果挂到具体档号上。

    B 通道只给款号（如 ``003``），库里是「款-色」档号（如 ``003-1``）。
    只有一个 active 档号时直接用；多个配色时取字典序最小并置 ``ambiguous``，
    交给复核员在界面上改——绝不因为配色不确定就把已有款判成新纹样。
    """
    if not kuan:
        return None, False
    patterns = session.scalars(
        select(Pattern)
        .where(
            Pattern.status == "active",
            Pattern.deleted_at.is_(None),
            Pattern.code.like(f"{kuan}-%"),
        )
        .order_by(Pattern.code)
    ).all()
    if not patterns:
        return None, False
    pattern = patterns[0]
    return (
        {
            "pattern_id": pattern.id,
            "code": pattern.code,
            "name": pattern.name,
            "description": pattern.description,
            "display_image_url": f"/api/v1/patterns/{pattern.id}/reference-image",
            "rank": None,
            "distance": None,
            "margin": None,
        },
        len(patterns) > 1,
    )


def _decide_match(
    session: Any,
    candidate_rows: list[dict[str, Any]],
    thresholds: ThresholdConfig | None = None,
) -> tuple[str, dict[str, Any] | None, dict[str, Any]]:
    """DB_HIT 仅在 Top-1 通过 gate 且纹样可展示时成立；否则 DB_MISS。

    返回 ``(decision, matched_pattern, assessment)``；``decision`` 保持二值以向后
    兼容，``assessment.level`` 提供 match / candidate / novel 三态与中文理由。
    """
    tau_distance = getattr(thresholds, "tau_distance", None) if thresholds else None
    tau_margin = getattr(thresholds, "tau_margin", None) if thresholds else None
    boundary = _match_boundary(tau_distance, tau_margin)
    matched_pattern: dict[str, Any] | None = None
    if candidate_rows:
        top = candidate_rows[0]
        if top.get("gate_passed"):
            pattern = session.get(Pattern, top.get("pattern_id"))
            if (
                pattern is not None
                and pattern.status == "active"
                and pattern.deleted_at is None
            ):
                matched_pattern = {
                    "pattern_id": pattern.id,
                    "code": pattern.code,
                    "name": pattern.name,
                    "description": pattern.description,
                    "parent_pattern_id": pattern.parent_pattern_id,
                    "color_variant": pattern.color_variant,
                    "display_image_url": f"/api/v1/patterns/{pattern.id}/reference-image",
                    "rank": top.get("rank"),
                    "distance": top.get("distance"),
                    "margin": top.get("margin"),
                }
    decision = "DB_HIT" if matched_pattern is not None else "DB_MISS"
    assessment = _assess_match(candidate_rows, matched_pattern, boundary)
    return decision, matched_pattern, assessment


def _decide_match_level(
    session: Any,
    decision: str,
    matched_pattern: dict[str, Any] | None,
    candidate_rows: list[dict[str, Any]],
) -> str:
    """分层判定：exact / same_parent_color_variant / none。"""
    if decision == "DB_HIT" and matched_pattern is not None:
        return "exact"
    if candidate_rows:
        pattern = session.get(Pattern, candidate_rows[0].get("pattern_id"))
        if pattern is not None and pattern.parent_pattern_id:
            return "same_parent_color_variant"
    return "none"


def _sync_intake_draft(
    session: Any,
    task: RecognitionTask,
    attempt: RecognitionAttempt,
    decision: str,
) -> tuple[IntakeDraft | None, bool]:
    """DB_HIT 时收束未决草稿；DB_MISS 时保证每任务一条待入库草稿。"""
    draft = session.scalar(select(IntakeDraft).where(IntakeDraft.task_id == task.id))
    if decision == "DB_HIT":
        if draft is not None and draft.status == "pending":
            draft.status = "superseded"
            draft.decided_at = utc_now()
        return draft, False
    if draft is not None:
        return draft, False
    draft = IntakeDraft(
        id=new_uuid(),
        task_id=task.id,
        attempt_id=attempt.id,
        source_asset_id=task.original_asset_id,
        intake_description=task.intake_description,
        proposed_name=_draft_name(task.intake_description),
        status="pending",
    )
    session.add(draft)
    session.flush()
    return draft, True


def _draft_name(description: str | None) -> str | None:
    if not description:
        return None
    collapsed = " ".join(description.split())
    return collapsed[:60] or None


def _error_code(exc: Exception) -> str:
    if isinstance(exc, (AppError, AlgorithmError)):
        return exc.code
    return "INTERNAL_ERROR"


def _duration_ms(started: float) -> int:
    return max(0, int(round((time.perf_counter() - started) * 1000.0)))


def _elapsed_since(started: datetime, finished: datetime) -> int:
    return max(0, int(round((finished - ensure_utc(started)).total_seconds() * 1000.0)))


def _model_manifest(model: ModelVersion | None) -> dict[str, Any]:
    if model is None:
        return {}
    artifact = model.artifact_manifest_json or {}
    manifest = artifact.get("manifest") if isinstance(artifact, dict) else None
    return manifest if isinstance(manifest, dict) else {}

_recognition_service: RecognitionService | None = None
_recognition_service_lock = threading.Lock()


def get_recognition_service() -> RecognitionService:
    """进程内唯一运行时；不依赖 api.deps，避免路由与服务层循环导入。"""
    global _recognition_service
    if _recognition_service is None:
        with _recognition_service_lock:
            if _recognition_service is None:
                settings = get_settings()
                _recognition_service = RecognitionService(
                    settings=settings,
                    storage=LocalStorage(settings),
                    audit=AuditService(),
                )
    return _recognition_service


async def recognize(attempt_id: str) -> dict[str, Any]:
    """供 api/tasks.py 的 BoundedSingleWorker 直接调用的模块级入口。"""
    return await get_recognition_service().recognize(attempt_id)


def startup_recovery() -> dict[str, int]:
    """与 recognize 使用同一服务实例执行过期 attempt 启动恢复。"""
    return get_recognition_service().startup_recovery()