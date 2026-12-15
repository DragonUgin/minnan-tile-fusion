import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.logging import request_id_context
from app.core.security import sanitize_audit_value
from app.models import AuditLog, User


class AuditService:
    def record(
        self,
        session: Session,
        actor: User | None,
        action: str,
        resource_type: str | None = None,
        resource_id: str | None = None,
        result: str = "success",
        error_code: str | None = None,
        details: dict[str, Any] | None = None,
        source_summary: str | None = None,
    ) -> AuditLog:
        entry = AuditLog(
            actor_user_id=actor.id if actor else None,
            actor_role_snapshot=actor.role if actor else None,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            request_id=request_id_context.get() or str(uuid.uuid4()),
            result=result,
            error_code=error_code,
            details_json=sanitize_audit_value(details or {}),
            source_summary=source_summary[:256] if source_summary else None,
        )
        session.add(entry)
        return entry