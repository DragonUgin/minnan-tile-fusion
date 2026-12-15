from collections.abc import Callable
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.errors import forbidden
from app.core.security import SESSION_COOKIE_NAME
from app.db.session import get_db
from app.services.assets import AssetService
from app.services.audit import AuditService
from app.services.auth import AuthService, Principal
from app.services.configs import ConfigService
from app.services.idempotency import IdempotencyService
from app.services.model_build import ModelBuildService
from app.services.models import ModelService
from app.services.monitoring import MonitoringService
from app.services.patterns import PatternService
from app.services.sample_imports import SampleImportService
from app.services.samples import SampleService
from app.storage.local import LocalStorage

Database = Annotated[Session, Depends(get_db)]
SettingsDependency = Annotated[Settings, Depends(get_settings)]


@lru_cache(maxsize=1)
def get_storage() -> LocalStorage:
    return LocalStorage(get_settings())


@lru_cache(maxsize=1)
def get_audit_service() -> AuditService:
    return AuditService()


@lru_cache(maxsize=1)
def get_idempotency_service() -> IdempotencyService:
    return IdempotencyService(get_settings(), get_audit_service())


@lru_cache(maxsize=1)
def get_auth_service() -> AuthService:
    return AuthService(get_settings(), get_audit_service())


@lru_cache(maxsize=1)
def get_asset_service() -> AssetService:
    return AssetService()


@lru_cache(maxsize=1)
def get_sample_service() -> SampleService:
    return SampleService(get_audit_service(), get_idempotency_service())


@lru_cache(maxsize=1)
def get_import_service() -> SampleImportService:
    return SampleImportService(
        get_settings(),
        get_storage(),
        get_asset_service(),
        get_sample_service(),
        get_audit_service(),
        get_idempotency_service(),
    )


@lru_cache(maxsize=1)
def get_pattern_service() -> PatternService:
    return PatternService(get_audit_service())


@lru_cache(maxsize=1)
def get_config_service() -> ConfigService:
    return ConfigService(get_audit_service(), get_idempotency_service())


@lru_cache(maxsize=1)
def get_model_service() -> ModelService:
    return ModelService(
        get_settings(),
        get_storage(),
        get_asset_service(),
        get_audit_service(),
        get_idempotency_service(),
    )


@lru_cache(maxsize=1)
def get_model_build_service() -> ModelBuildService:
    return ModelBuildService(
        get_settings(),
        get_storage(),
        get_asset_service(),
        get_model_service(),
        get_audit_service(),
        get_idempotency_service(),
    )


@lru_cache(maxsize=1)
def get_monitoring_service() -> MonitoringService:
    return MonitoringService(get_storage(), get_model_service())


def get_principal(
    request: Request,
    session: Database,
    auth: Annotated[AuthService, Depends(get_auth_service)],
) -> Principal:
    principal = auth.resolve(session, request.cookies.get(SESSION_COOKIE_NAME))
    request.state.principal = principal
    return principal


def require_roles(*roles: str) -> Callable[..., Principal]:
    def dependency(
        request: Request,
        session: Database,
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> Principal:
        if principal.user.role not in roles:
            with session.begin():
                get_audit_service().record(
                    session,
                    principal.user,
                    "authorization.denied",
                    details={"path": request.url.path, "required_roles": list(roles)},
                    result="denied",
                    error_code="FORBIDDEN",
                )
            raise forbidden()
        return principal

    return dependency


Authenticated = Annotated[Principal, Depends(get_principal)]
Admin = Annotated[Principal, Depends(require_roles("admin"))]
PatternReader = Annotated[Principal, Depends(require_roles("admin", "reviewer"))]