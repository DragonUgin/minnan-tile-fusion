from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from app.api.deps import Authenticated, Database, get_auth_service
from app.core.config import Settings, get_settings
from app.core.responses import success
from app.core.security import SESSION_COOKIE_NAME
from app.schemas.auth import ChangePasswordRequest, LoginRequest, RegisterRequest
from app.services.auth import AuthService, user_dict

router = APIRouter(prefix="/auth", tags=["auth"])


def _with_session_cookie(
    response: Response, token: str, max_age: int, settings: Settings
) -> Response:
    response.set_cookie(
        SESSION_COOKIE_NAME,
        token,
        max_age=max_age,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    return response


@router.post("/login")
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    session: Database,
    auth: Annotated[AuthService, Depends(get_auth_service)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Response:
    user, token, max_age = auth.login(
        session,
        payload.username,
        payload.password,
        request.headers.get("user-agent"),
        request.client.host if request.client else None,
    )
    result = success(user_dict(user))
    return _with_session_cookie(result, token, max_age, settings)


@router.post("/register")
def register(
    payload: RegisterRequest,
    request: Request,
    session: Database,
    auth: Annotated[AuthService, Depends(get_auth_service)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Response:
    user, token, max_age = auth.register(
        session,
        payload.username,
        payload.password,
        payload.display_name,
        request.headers.get("user-agent"),
        request.client.host if request.client else None,
    )
    return _with_session_cookie(success(user_dict(user)), token, max_age, settings)


@router.post("/logout")
def logout(
    principal: Authenticated,
    session: Database,
    auth: Annotated[AuthService, Depends(get_auth_service)],
) -> Response:
    auth.logout(session, principal)
    response = success({"logged_out": True})
    response.delete_cookie(SESSION_COOKIE_NAME, path="/", httponly=True, samesite="lax")
    return response


@router.get("/me")
def me(principal: Authenticated) -> Response:
    return success(user_dict(principal.user))


@router.post("/change-password")
def change_password(
    payload: ChangePasswordRequest,
    principal: Authenticated,
    session: Database,
    auth: Annotated[AuthService, Depends(get_auth_service)],
) -> Response:
    auth.change_password(session, principal, payload.current_password, payload.new_password)
    return success({"changed": True, "other_sessions_revoked": True})