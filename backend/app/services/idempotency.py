import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import bad_request, conflict
from app.core.security import ensure_utc, utc_now
from app.models import IdempotencyRecord, User
from app.services.audit import AuditService
from app.storage.formats import canonical_json_bytes


@dataclass(frozen=True)
class OperationResult:
    data: dict[str, Any]
    status_code: int
    replay: bool = False


Handler = Callable[[], tuple[dict[str, Any], int, str | None, str | None]]


def request_hash(operation: str, payload: Any, uploaded_content_sha256: str = "") -> str:
    digest = hashlib.sha256()
    digest.update(operation.encode("utf-8"))
    digest.update(canonical_json_bytes(payload))
    digest.update(uploaded_content_sha256.encode("ascii"))
    return digest.hexdigest()


class IdempotencyService:
    def __init__(self, settings: Settings, audit: AuditService) -> None:
        self.settings = settings
        self.audit = audit

    def execute(
        self,
        session: Session,
        actor: User,
        operation: str,
        key: str,
        payload: Any,
        handler: Handler,
        uploaded_content_sha256: str = "",
    ) -> OperationResult:
        self._validate_key(key)
        digest = request_hash(operation, payload, uploaded_content_sha256)
        with session.begin():
            statement = select(IdempotencyRecord).where(
                IdempotencyRecord.user_id == actor.id,
                IdempotencyRecord.operation == operation,
                IdempotencyRecord.idempotency_key == key,
            )
            record = session.scalar(statement)
            if record is not None:
                if record.request_hash != digest:
                    raise conflict(
                        "IDEMPOTENCY_PAYLOAD_CONFLICT", "同一幂等键对应了不同请求内容"
                    )
                if ensure_utc(record.expires_at) <= utc_now():
                    session.delete(record)
                    session.flush()
                else:
                    self.audit.record(
                        session,
                        actor,
                        f"{operation}.replay",
                        record.resource_type,
                        record.resource_id,
                        details={"idempotency_key": key},
                    )
                    return OperationResult(record.response_json, record.response_status, True)
            data, status_code, resource_type, resource_id = handler()
            session.add(
                IdempotencyRecord(
                    user_id=actor.id,
                    operation=operation,
                    idempotency_key=key,
                    request_hash=digest,
                    resource_type=resource_type,
                    resource_id=resource_id,
                    response_status=status_code,
                    response_json=data,
                    expires_at=utc_now() + timedelta(seconds=self.settings.idempotency_ttl_seconds),
                )
            )
            return OperationResult(data, status_code)

    def update_response(
        self,
        session: Session,
        actor: User,
        operation: str,
        key: str,
        data: dict[str, Any],
        status_code: int,
    ) -> None:
        with session.begin():
            record = session.scalar(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.user_id == actor.id,
                    IdempotencyRecord.operation == operation,
                    IdempotencyRecord.idempotency_key == key,
                )
            )
            if record is not None:
                record.response_json = data
                record.response_status = status_code

    @staticmethod
    def _validate_key(key: str) -> None:
        if not 1 <= len(key) <= 128 or any(not character.isprintable() for character in key):
            raise bad_request("VALIDATION_ERROR", "Idempotency-Key格式无效")