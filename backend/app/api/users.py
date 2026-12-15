from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response

from app.api.deps import Admin, Authenticated, Database, get_auth_service
from app.core.errors import forbidden
from app.core.responses import success
from app.core.security import SESSION_COOKIE_NAME
from app.schemas.auth import PasswordResetRequest, UserCreateRequest, UserPatchRequest
from app.services.auth import AuthService

router = APIRouter(prefix="/users", tags=["users"])


@router.get("")
def list_users(
    admin: Admin,
    session: Database,
    auth: Annotated[AuthService, Depends(get_auth_service)],
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    role: Literal["admin", "reviewer", "user"] | None = None,
    status: Literal["active", "disabled"] | None = None,
) -> Response:
    return success(auth.list_users(session, page, page_size, role, status))


@router.post("")
def create_user(
    payload: UserCreateRequest,
    admin: Admin,
    session: Database,
    auth: Annotated[AuthService, Depends(get_auth_service)],
) -> Response:
    data = auth.create_user(
        session,
        admin.user,
        payload.username,
        payload.display_name,
        payload.password,
        payload.role,
        payload.must_change_password,
    )
    return success(data, 201)


@router.get("/{user_id}")
def get_user(
    user_id: UUID,
    admin: Admin,
    session: Database,
    auth: Annotated[AuthService, Depends(get_auth_service)],
) -> Response:
    return success(auth.get_user(session, str(user_id)))


@router.patch("/{user_id}")
def patch_user(
    user_id: UUID,
    payload: UserPatchRequest,
    admin: Admin,
    session: Database,
    auth: Annotated[AuthService, Depends(get_auth_service)],
) -> Response:
    changes = payload.model_dump(exclude_unset=True)
    return success(auth.patch_user(session, admin.user, str(user_id), changes))


@router.post("/{user_id}/password-reset")
def reset_password(
    user_id: UUID,
    payload: PasswordResetRequest,
    admin: Admin,
    session: Database,
    auth: Annotated[AuthService, Depends(get_auth_service)],
) -> Response:
    auth.reset_password(session, admin.user, str(user_id), payload.temporary_password)
    return success({"reset": True, "sessions_revoked": True})


@router.post("/{user_id}/sessions/revoke")
def revoke_sessions(
    user_id: UUID,
    principal: Authenticated,
    session: Database,
    auth: Annotated[AuthService, Depends(get_auth_service)],
) -> Response:
    if principal.user.role != "admin" and principal.user.id != str(user_id):
        raise forbidden()
    auth.revoke_sessions(session, principal.user, str(user_id))
    response = success({"revoked": True})
    if principal.user.id == str(user_id):
        response.delete_cookie(SESSION_COOKIE_NAME, path="/", httponly=True, samesite="lax")
    return response