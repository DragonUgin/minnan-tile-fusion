import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.algorithms.config import CONFIG_SCHEMA_VERSION, AlgorithmConfig
from app.algorithms.errors import AlgorithmError
from app.core.errors import bad_request, conflict, not_found
from app.core.security import isoformat, utc_now
from app.models import ConfigVersion, User
from app.repositories.common import paginate
from app.schemas.configs import ConfigDocument
from app.services.audit import AuditService
from app.services.idempotency import IdempotencyService, OperationResult
from app.storage.formats import canonical_json_bytes, sha256_json


class ConfigService:
    def __init__(self, audit: AuditService, idempotency: IdempotencyService) -> None:
        self.audit = audit
        self.idempotency = idempotency

    def list(self, session: Session, page: int, page_size: int, status: str | None) -> dict[str, Any]:
        statement = select(ConfigVersion)
        if status:
            statement = statement.where(ConfigVersion.status == status)
        result = paginate(session, statement.order_by(ConfigVersion.created_at.desc()), page, page_size)
        return {**result.as_dict(), "items": [config_dict(item) for item in result.items]}

    def get(self, session: Session, config_id: str) -> dict[str, Any]:
        return config_dict(self._get(session, config_id))

    def create(self, session: Session, actor: User, name: str, version: str, config: ConfigDocument, key: str) -> OperationResult:
        document = _normalized_document(config.model_dump(mode="json"))
        payload = {"name": name, "version": version, "config": document}

        def handler() -> tuple[dict[str, Any], int, str | None, str | None]:
            digest = sha256_json(document)
            duplicate = session.scalar(
                select(ConfigVersion).where(
                    (ConfigVersion.sha256 == digest)
                    | ((ConfigVersion.name == name) & (ConfigVersion.version == version))
                )
            )
            if duplicate:
                raise conflict("DUPLICATE_CONTENT", "配置名称版本或内容哈希已存在")
            record = ConfigVersion(
                name=name,
                version=version,
                schema_version=CONFIG_SCHEMA_VERSION,
                config_json=document,
                sha256=digest,
                created_by=actor.id,
            )
            session.add(record)
            session.flush()
            self.audit.record(session, actor, "configs.create", "config", record.id)
            return config_dict(record), 201, "config", record.id

        return self.idempotency.execute(session, actor, "config_create", key, payload, handler)

    def patch(self, session: Session, actor: User, config_id: str, config: ConfigDocument, key: str) -> OperationResult:
        document = _normalized_document(config.model_dump(mode="json"))
        payload = {"config_id": config_id, "config": document}

        def handler() -> tuple[dict[str, Any], int, str | None, str | None]:
            record = self._get(session, config_id)
            if record.status != "draft":
                raise conflict("TASK_STATE_CONFLICT", "只有草稿配置可以修改")
            digest = sha256_json(document)
            duplicate = session.scalar(
                select(ConfigVersion).where(ConfigVersion.sha256 == digest, ConfigVersion.id != record.id)
            )
            if duplicate:
                raise conflict("DUPLICATE_CONTENT", "相同配置内容已存在")
            record.schema_version = CONFIG_SCHEMA_VERSION
            record.config_json = document
            record.sha256 = digest
            record.validation_json = {}
            self.audit.record(session, actor, "configs.patch", "config", record.id)
            return config_dict(record), 200, "config", record.id

        return self.idempotency.execute(session, actor, "config_patch", key, payload, handler)

    def validate(self, session: Session, actor: User, config_id: str, key: str) -> OperationResult:
        return self._transition(session, actor, config_id, key, "validate")

    def publish(self, session: Session, actor: User, config_id: str, key: str) -> OperationResult:
        return self._transition(session, actor, config_id, key, "publish")

    def retire(self, session: Session, actor: User, config_id: str, key: str) -> OperationResult:
        return self._transition(session, actor, config_id, key, "retire")

    def _transition(self, session: Session, actor: User, config_id: str, key: str, action: str) -> OperationResult:
        def handler() -> tuple[dict[str, Any], int, str | None, str | None]:
            record = self._get(session, config_id)
            if action in {"validate", "publish"}:
                if record.sha256 != sha256_json(record.config_json):
                    raise conflict("TASK_STATE_CONFLICT", "配置草稿哈希不匹配")
                normalized = _normalized_document(record.config_json)
                # dataclass 可能产生 tuple，而 DB JSON 读取为 list；按规范化内容比较。
                if sha256_json(normalized) != sha256_json(record.config_json):
                    raise bad_request("VALIDATION_ERROR", "配置不是完整的AlgorithmConfig快照")
            if action == "validate":
                if record.status != "draft":
                    raise conflict("TASK_STATE_CONFLICT", "只有草稿配置可以校验")
                record.status = "validated"
                record.schema_version = CONFIG_SCHEMA_VERSION
                record.validation_json = {
                    "valid": True,
                    "schema_version": CONFIG_SCHEMA_VERSION,
                    "config_sha256": record.sha256,
                    "validated_at": isoformat(utc_now()),
                }
            elif action == "publish":
                if record.status != "validated":
                    raise conflict("TASK_STATE_CONFLICT", "只有已校验配置可以发布")
                record.status = "published"
                record.published_by = actor.id
                record.published_at = utc_now()
            else:
                if record.status != "published":
                    raise conflict("TASK_STATE_CONFLICT", "只有已发布配置可以停用")
                record.status = "retired"
            self.audit.record(session, actor, f"configs.{action}", "config", record.id)
            return config_dict(record), 200, "config", record.id

        return self.idempotency.execute(session, actor, f"config_{action}", key, {"config_id": config_id}, handler)

    @staticmethod
    def _get(session: Session, config_id: str) -> ConfigVersion:
        record = session.get(ConfigVersion, config_id)
        if record is None:
            raise not_found("配置")
        return record


def _normalized_document(document: dict[str, Any]) -> dict[str, Any]:
    try:
        config = AlgorithmConfig.from_dict(document)
        canonical = canonical_json_bytes(config.to_dict())
        return json.loads(canonical.decode("utf-8"))
    except AlgorithmError as exc:
        raise bad_request("VALIDATION_ERROR", exc.message, exc.details) from exc


def config_dict(record: ConfigVersion) -> dict[str, Any]:
    return {
        "id": record.id,
        "name": record.name,
        "version": record.version,
        "schema_version": record.schema_version,
        "config": record.config_json,
        "sha256": record.sha256,
        "status": record.status,
        "created_by": record.created_by,
        "published_by": record.published_by,
        "published_at": isoformat(record.published_at),
        "validation": record.validation_json,
        "created_at": isoformat(record.created_at),
        "updated_at": isoformat(record.updated_at),
    }