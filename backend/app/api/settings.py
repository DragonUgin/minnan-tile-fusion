from typing import Annotated

from fastapi import APIRouter, Depends, Response

from app.api.deps import Admin, Database, get_audit_service
from app.core.config import Settings, get_settings
from app.core.responses import success
from app.schemas.settings import CleaningProviderTest, CleaningProviderUpdate
from app.services import cleaning_config

router = APIRouter(prefix="/settings", tags=["settings"])
SettingsDependency = Annotated[Settings, Depends(get_settings)]
AuditDependency = Annotated[object, Depends(get_audit_service)]


@router.get("/cleaning-provider")
def get_cleaning_provider(
    admin: Admin, settings: SettingsDependency
) -> Response:
    return success(cleaning_config.public_provider(settings))


@router.put("/cleaning-provider")
def update_cleaning_provider(
    payload: CleaningProviderUpdate,
    admin: Admin,
    session: Database,
    settings: SettingsDependency,
    audit: AuditDependency,
) -> Response:
    with session.begin():
        public = cleaning_config.save_provider(
            settings,
            payload.base_url,
            payload.model,
            payload.api_key,
            payload.thinking_enabled,
        )
        audit.record(
            session,
            admin.user,
            "settings.cleaning_provider_update",
            "settings",
            None,
            details={
                "base_url": public["base_url"],
                "model": public["model"],
                "thinking_enabled": public["thinking_enabled"],
                "key_last4": public["key_last4"],
            },
        )
    return success(public)


@router.put("/cleaning-provider/api-key")
def update_cleaning_provider_key(
    payload: dict, admin: Admin, session: Database, settings: SettingsDependency, audit: AuditDependency
) -> Response:
    """只修改密钥：接口地址与模型保持不变。"""
    with session.begin():
        public = cleaning_config.update_api_key(settings, str(payload.get("api_key") or ""))
        audit.record(
            session, admin.user, "settings.cleaning_provider_update", "settings", None,
            details={"base_url": public["base_url"], "model": public["model"], "thinking_enabled": public["thinking_enabled"], "key_last4": public["key_last4"], "changed": "api_key"},
        )
    return success(public)


@router.delete("/cleaning-provider/api-key")
def delete_cleaning_provider_key(
    admin: Admin, session: Database, settings: SettingsDependency, audit: AuditDependency
) -> Response:
    """删除密钥：接口地址与模型保留，密钥清空。"""
    with session.begin():
        public = cleaning_config.clear_api_key(settings)
        audit.record(
            session, admin.user, "settings.cleaning_provider_update", "settings", None,
            details={"base_url": public["base_url"], "model": public["model"], "thinking_enabled": public["thinking_enabled"], "key_last4": "", "changed": "api_key_deleted"},
        )
    return success(public)


@router.post("/cleaning-provider/test")
def test_cleaning_provider(
    payload: CleaningProviderTest,
    admin: Admin,
    settings: SettingsDependency,
) -> Response:
    result = cleaning_config.test_provider(
        settings,
        payload.base_url,
        payload.model,
        payload.api_key,
        payload.thinking_enabled,
    )
    return success(result)