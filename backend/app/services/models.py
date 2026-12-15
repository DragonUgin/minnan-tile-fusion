import hashlib
from typing import Any, BinaryIO
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.algorithms.config import AlgorithmConfig
from app.algorithms.model_package import (
    MODEL_SCHEMA_VERSION,
    load_package,
    validate_semantics,
)
from app.algorithms.recognizer import TileRecognizer
from app.core.config import Settings
from app.core.errors import AppError, bad_request, conflict, not_found
from app.core.security import utc_now
from app.models import ConfigVersion, ModelVersion, Pattern, User
from app.repositories.models import ModelRepository
from app.services.assets import AssetService
from app.services.audit import AuditService
from app.services.idempotency import IdempotencyService, OperationResult
from app.services.model_serialization import (
    SYNTHETIC_WARNING,
    artifact_manifest_document,
    model_dict,
)
from app.storage.formats import canonical_json_bytes, sha256_json
from app.storage.local import LocalStorage


class ModelService:
    def __init__(
        self,
        settings: Settings,
        storage: LocalStorage,
        assets: AssetService,
        audit: AuditService,
        idempotency: IdempotencyService,
    ) -> None:
        self.settings = settings
        self.storage = storage
        self.assets = assets
        self.audit = audit
        self.idempotency = idempotency
        self.repository = ModelRepository()

    def list(self, session: Session, page: int, page_size: int, status: str | None, data_origin: str | None) -> dict[str, Any]:
        result = self.repository.list(session, page, page_size, status, data_origin)
        return {**result.as_dict(), "items": [model_dict(item) for item in result.items]}

    def get(self, session: Session, model_id: str) -> dict[str, Any]:
        return model_dict(self._get(session, model_id))

    def current(self, session: Session) -> dict[str, Any]:
        query = select(ModelVersion).where(ModelVersion.is_current.is_(True))
        deleted_at = getattr(ModelVersion, "deleted_at", None)
        if deleted_at is not None:
            query = query.where(deleted_at.is_(None))
        record = session.scalar(query)
        if record is None:
            raise conflict("MODEL_NOT_PUBLISHED", "没有可用的已发布模型")
        data = self.get(session, record.id)
        config = session.get(ConfigVersion, record.config_version_id)
        data["config_sha256"] = config.sha256 if config is not None else None
        data.setdefault("synthetic_warning", None)
        return data

    def import_package(
        self,
        session: Session,
        actor: User,
        manifest_stream: BinaryIO,
        artifact_stream: BinaryIO,
        artifact_filename: str | None,
        key: str,
    ) -> OperationResult:
        try:
            manifest_bytes = self.storage.receive_bytes(manifest_stream, 1024 * 1024)
            stored = self.storage.store_model_package(
                manifest_bytes,
                artifact_stream,
                artifact_filename,
                self.settings.model_max_upload_bytes,
            )
        except AppError as exc:
            if exc.code == "MODEL_ARTIFACT_INVALID":
                raise
            if exc.code in {"VALIDATION_ERROR", "IMAGE_TOO_LARGE"}:
                raise bad_request("MODEL_ARTIFACT_INVALID", "模型manifest或arrays.npz上传无效") from exc
            raise
        try:
            manifest, report = self._load_and_validate_package(
                stored.storage_key, expected_hash=None
            )
            version = _manifest_version(manifest)
            config_hash = _manifest_config_hash(manifest)
            manifest_hash = str(report["manifest_hash"])
            payload = {"schema_version": MODEL_SCHEMA_VERSION, "model_version": version}
            uploaded_hash = hashlib.sha256(
                (stored.arrays.sha256 + manifest_hash).encode("ascii")
            ).hexdigest()

            def handler() -> tuple[dict[str, Any], int, str | None, str | None]:
                if session.scalar(select(ModelVersion).where(ModelVersion.version == version)):
                    raise conflict("DUPLICATE_CONTENT", "模型版本已存在")
                config = session.scalar(
                    select(ConfigVersion).where(
                        ConfigVersion.sha256 == config_hash,
                        ConfigVersion.status == "published",
                    )
                )
                if config is None:
                    raise bad_request(
                        "MODEL_ARTIFACT_INVALID",
                        "模型内嵌AlgorithmConfig没有匹配的已发布配置版本",
                    )
                self.assets.create_binary(
                    session,
                    actor,
                    stored.arrays,
                    "model_package",
                    "application/octet-stream",
                    "NPZ",
                    {
                        "allow_pickle": False,
                        "schema_version": MODEL_SCHEMA_VERSION,
                        "manifest_hash": manifest_hash,
                    },
                )
                record = ModelVersion(
                    version=version,
                    status="draft",
                    algorithm_name="TileRecognizer",
                    algorithm_version=_manifest_algorithm_version(manifest),
                    schema_version=MODEL_SCHEMA_VERSION,
                    config_version_id=config.id,
                    dataset_manifest_hash=manifest.get("dataset_manifest_hash") or None,
                    artifact_manifest_hash=manifest_hash,
                    dataset_manifest_json={},
                    dependency_manifest_json=manifest.get("dependencies", {}),
                    thresholds_json=manifest.get("thresholds", {}),
                    seed_json=manifest.get("seeds", {}),
                    artifact_manifest_json=artifact_manifest_document(manifest, manifest_hash),
                    model_storage_key=stored.storage_key,
                    data_origin=manifest["data_origin"],
                    is_synthetic=manifest["data_origin"] == "synthetic",
                    validation_json={"status": "draft", "import_check": report},
                    created_by=actor.id,
                )
                session.add(record)
                session.flush()
                self.audit.record(
                    session,
                    actor,
                    "models.import",
                    "model",
                    record.id,
                    details={"manifest_hash": manifest_hash, "package_format": "directory"},
                )
                return model_dict(record), 201, "model", record.id

            result = self.idempotency.execute(
                session,
                actor,
                "model_import",
                key,
                payload,
                handler,
                uploaded_hash,
            )
            if result.replay:
                self._cleanup(stored.storage_key)
            return result
        except Exception:
            self._cleanup(stored.storage_key)
            raise

    def validate(self, session: Session, actor: User, model_id: str, key: str) -> OperationResult:
        def prepare() -> tuple[dict[str, Any], int, str | None, str | None]:
            record = self._get(session, model_id)
            if record.status not in {"draft", "failed"}:
                raise conflict("TASK_STATE_CONFLICT", "只有草稿或失败模型可以重新验证")
            if not record.model_storage_key or not record.artifact_manifest_hash:
                raise bad_request("MODEL_ARTIFACT_INVALID", "模型缺少受控目录包")
            return model_dict(record), 202, "model", record.id

        initial = self.idempotency.execute(
            session, actor, "model_validate", key, {"model_id": model_id}, prepare
        )
        if initial.replay:
            return initial
        try:
            record = self._get(session, model_id)
            storage_key = record.model_storage_key
            artifact_hash = record.artifact_manifest_hash
            session.commit()
            manifest, report = self._load_and_validate_package(storage_key, artifact_hash)
            with session.begin():
                current = self._get(session, model_id)
                if current.status not in {"draft", "failed"}:
                    raise conflict("TASK_STATE_CONFLICT", "模型验证状态已变化")
                if (
                    current.model_storage_key != storage_key
                    or current.artifact_manifest_hash != artifact_hash
                ):
                    raise bad_request("MODEL_ARTIFACT_INVALID", "模型包引用在验证期间已变化")
                config = session.get(ConfigVersion, current.config_version_id)
                if config is None or sha256_json(config.config_json) != _manifest_config_hash(manifest):
                    raise bad_request("MODEL_ARTIFACT_INVALID", "模型配置快照与配置版本不一致")
                current.status = "validated"
                current.failure_code = None
                current.validated_at = utc_now()
                current.schema_version = MODEL_SCHEMA_VERSION
                current.artifact_manifest_json = artifact_manifest_document(manifest, artifact_hash)
                current.validation_json = {
                    "valid": True,
                    "structural": report["package"],
                    "algorithm": report,
                    "data_origin": current.data_origin,
                    **({"synthetic_warning": SYNTHETIC_WARNING} if current.is_synthetic else {}),
                }
                self.audit.record(session, actor, "models.validate", "model", current.id)
                data = model_dict(current)
            self.idempotency.update_response(session, actor, "model_validate", key, data, 200)
            return OperationResult(data, 200)
        except Exception as exc:
            session.rollback()
            code = exc.code if isinstance(exc, AppError) else "MODEL_ARTIFACT_INVALID"
            with session.begin():
                current = self._get(session, model_id)
                current.status = "failed"
                current.failure_code = code
                current.validation_json = {"valid": False, "error_code": code}
                self.audit.record(
                    session,
                    actor,
                    "models.validate",
                    "model",
                    current.id,
                    result="failure",
                    error_code=code,
                )
                data = model_dict(current)
            self.idempotency.update_response(session, actor, "model_validate", key, data, 200)
            raise

    def publish(self, session: Session, actor: User, model_id: str, key: str) -> OperationResult:
        return self._transition(session, actor, "publish", key, model_id=model_id)

    def retire(self, session: Session, actor: User, model_id: str, key: str) -> OperationResult:
        return self._transition(session, actor, "retire", key, model_id=model_id)

    def rollback(self, session: Session, actor: User, model_id: str, key: str) -> OperationResult:
        return self._transition(session, actor, "rollback", key, model_id=model_id)

    def _transition(self, session: Session, actor: User, action: str, key: str, model_id: str) -> OperationResult:
        if action == "retire":
            def retire_handler() -> tuple[dict[str, Any], int, str | None, str | None]:
                record = self._get(session, model_id)
                if record.status != "published" or record.is_current:
                    raise conflict("TASK_STATE_CONFLICT", "当前默认模型不能停用")
                record.status = "retired"
                self.audit.record(session, actor, "models.retire", "model", record.id)
                return model_dict(record), 200, "model", record.id

            return self.idempotency.execute(
                session, actor, "model_retire", key, {"model_id": model_id}, retire_handler
            )

        def prepare() -> tuple[dict[str, Any], int, str | None, str | None]:
            record = self._get(session, model_id)
            self._check_transition(record, action)
            if not record.model_storage_key or not record.artifact_manifest_hash:
                raise bad_request("MODEL_ARTIFACT_INVALID", "模型缺少受控目录包")
            return model_dict(record), 202, "model", record.id

        initial = self.idempotency.execute(
            session, actor, f"model_{action}", key, {"model_id": model_id}, prepare
        )
        if initial.replay:
            return initial
        try:
            record = self._get(session, model_id)
            storage_key = record.model_storage_key
            artifact_hash = record.artifact_manifest_hash
            session.commit()
            # 真实包校验在 DB 事务外执行；映射和状态迁移使用新的短事务。
            manifest, report = self._load_and_validate_package(storage_key, artifact_hash)
            with session.begin():
                current = self._get(session, model_id)
                self._check_transition(current, action)
                if current.model_storage_key != storage_key or current.artifact_manifest_hash != artifact_hash:
                    raise bad_request("MODEL_ARTIFACT_INVALID", "模型包引用在发布前已变化")
                class_pattern_map = resolve_class_pattern_map(session, manifest.get("class_labels"))
                document = artifact_manifest_document(manifest, artifact_hash)
                document["class_pattern_map"] = class_pattern_map
                current.artifact_manifest_json = document
                current.validation_json = {
                    **(current.validation_json or {}),
                    "valid": True,
                    "publication_check": report,
                    "class_pattern_map": class_pattern_map,
                }
                session.execute(update(ModelVersion).values(is_current=False))
                current.status = "published"
                current.is_current = True
                current.published_by = actor.id
                current.published_at = utc_now()
                current.failure_code = None
                self.audit.record(session, actor, f"models.{action}", "model", current.id)
                data = model_dict(current)
            self.idempotency.update_response(session, actor, f"model_{action}", key, data, 200)
            return OperationResult(data, 200)
        except Exception:
            session.rollback()
            raise

    def _load_and_validate_package(
        self, storage_key: str, expected_hash: str | None
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        try:
            package_dir = self.storage.model_directory_path(storage_key)
            loaded = load_package(package_dir)
            required_fields = {
                "config",
                "class_labels",
                "feature_groups",
                "vocabulary",
                "idf",
                "pca",
                "covariance",
                "seeds",
                "thresholds",
            }
            missing = sorted(required_fields - set(loaded.manifest))
            if missing:
                raise bad_request(
                    "MODEL_ARTIFACT_INVALID", "manifest缺少完整算法快照字段", {"missing": missing}
                )
            _manifest_config_hash(loaded.manifest)
            semantics = validate_semantics(loaded.manifest, loaded.arrays)
            report = TileRecognizer.validate_package(package_dir)
            manifest_hash = loaded.manifest_hash
            if report.get("manifest_hash") != manifest_hash or report.get("package") != semantics:
                raise bad_request("MODEL_ARTIFACT_INVALID", "模型包重复校验结果不一致")
            if expected_hash is not None and manifest_hash != expected_hash:
                raise bad_request("MODEL_ARTIFACT_INVALID", "规范化manifest SHA-256已变化")
            canonical_json_bytes(loaded.manifest)
            canonical_json_bytes(report)
            return loaded.manifest, report
        except Exception as exc:
            if isinstance(exc, AppError) and exc.code == "MODEL_ARTIFACT_INVALID":
                raise
            raise bad_request("MODEL_ARTIFACT_INVALID", "模型目录包未通过真实安全校验") from exc

    def _cleanup(self, storage_key: str) -> None:
        try:
            self.storage.delete_model_directory(storage_key)
        except AppError:
            pass

    @staticmethod
    def _check_transition(record: ModelVersion, action: str) -> None:
        if action == "publish" and record.status != "validated":
            raise conflict("TASK_STATE_CONFLICT", "只有已验证模型可以发布")
        if action == "rollback" and record.status not in {"validated", "published", "retired"}:
            raise conflict("TASK_STATE_CONFLICT", "只有已验证冻结版本可以回滚")

    @staticmethod
    def _get(session: Session, model_id: str) -> ModelVersion:
        record = session.get(ModelVersion, model_id)
        if record is None:
            raise not_found("模型")
        return record


def resolve_class_pattern_map(session: Session, labels: Any) -> dict[str, dict[str, str]]:
    """将每个模型标签唯一解析为未删除的 active Pattern（code 或 UUID id）。"""
    if not isinstance(labels, list) or not labels:
        raise bad_request("MODEL_ARTIFACT_INVALID", "模型manifest缺少有效class_labels")
    if any(not isinstance(label, str) or not label for label in labels) or len(set(labels)) != len(labels):
        raise bad_request("MODEL_ARTIFACT_INVALID", "模型class_labels为空、重复或类型无效")
    uuid_labels: dict[str, str] = {}
    for label in labels:
        try:
            uuid_labels[label] = str(UUID(label))
        except (ValueError, AttributeError):
            continue
    patterns = list(session.scalars(select(Pattern).where(Pattern.code.in_(labels))).all())
    if uuid_labels:
        patterns.extend(
            session.scalars(select(Pattern).where(Pattern.id.in_(list(uuid_labels.values())))).all()
        )
    by_label: dict[str, list[Pattern]] = {label: [] for label in labels}
    for pattern in patterns:
        for label in labels:
            if pattern.code == label or uuid_labels.get(label) == pattern.id:
                if all(existing.id != pattern.id for existing in by_label[label]):
                    by_label[label].append(pattern)
    result: dict[str, dict[str, str]] = {}
    used_patterns: set[str] = set()
    for label in labels:
        matches = by_label[label]
        if len(matches) != 1:
            raise bad_request(
                "MODEL_ARTIFACT_INVALID",
                "模型class_labels存在未知或歧义Pattern映射",
                {"label": label, "match_count": len(matches)},
            )
        pattern = matches[0]
        if pattern.status != "active" or pattern.deleted_at is not None:
            raise bad_request(
                "MODEL_ARTIFACT_INVALID", "模型class_labels映射的Pattern未激活或已删除", {"label": label}
            )
        if pattern.id in used_patterns:
            raise bad_request("MODEL_ARTIFACT_INVALID", "多个模型标签映射到同一Pattern", {"label": label})
        used_patterns.add(pattern.id)
        result[label] = {"pattern_id": pattern.id, "pattern_code": pattern.code}
    return result


def _manifest_version(manifest: dict[str, Any]) -> str:
    value = manifest.get("model_version")
    if not isinstance(value, str) or not 1 <= len(value) <= 64:
        raise bad_request("MODEL_ARTIFACT_INVALID", "manifest.model_version无效")
    return value


def _manifest_algorithm_version(manifest: dict[str, Any]) -> str:
    value = manifest.get("algorithm_version")
    if not isinstance(value, str) or not 1 <= len(value) <= 64:
        raise bad_request("MODEL_ARTIFACT_INVALID", "manifest.algorithm_version无效")
    return value


def _manifest_config_hash(manifest: dict[str, Any]) -> str:
    document = manifest.get("config")
    try:
        config = AlgorithmConfig.from_dict(document)
        normalized = config.to_dict()
        if sha256_json(normalized) != sha256_json(document):
            raise bad_request("MODEL_ARTIFACT_INVALID", "manifest.config不是完整AlgorithmConfig快照")
        return sha256_json(document)
    except AppError:
        raise
    except Exception as exc:
        raise bad_request("MODEL_ARTIFACT_INVALID", "manifest.config不是有效AlgorithmConfig") from exc