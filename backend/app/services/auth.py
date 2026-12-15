import secrets
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import bad_request, conflict, not_found, unauthorized
from app.core.security import (
    create_session_token,
    ensure_utc,
    hash_password,
    hash_session_token,
    isoformat,
    normalize_username,
    utc_now,
    validate_password,
    validate_username,
    verify_password,
)
from app.models import SessionRecord, User
from app.repositories.accounts import AccountRepository
from app.services.audit import AuditService


@dataclass(frozen=True)
class Principal:
    user: User
    session: SessionRecord


class AuthService:
    def __init__(self, settings: Settings, audit: AuditService) -> None:
        self.settings = settings
        self.audit = audit
        self.repository = AccountRepository()
        self._dummy_hash: str | None = None

    def login(
        self,
        session: Session,
        username: str,
        password: str,
        user_agent: str | None,
        ip_summary: str | None,
    ) -> tuple[User, str, int]:
        normalized = normalize_username(username)
        token: str | None = None
        max_age = self.settings.session_ttl_seconds
        user: User | None = None
        invalid = False
        with session.begin():
            user = self.repository.by_username(session, normalized)
            password_hash = user.password_hash if user else self._get_dummy_hash()
            valid = verify_password(password, password_hash)
            invalid = user is None or not valid or user.status != "active"
            if invalid:
                self.audit.record(
                    session,
                    user,
                    "auth.login",
                    "user",
                    user.id if user else None,
                    result="denied",
                    error_code="AUTH_INVALID_CREDENTIALS",
                    source_summary=ip_summary,
                )
            else:
                token, max_age = self._issue_session(session, user, user_agent, ip_summary)
                self.audit.record(
                    session, user, "auth.login", "user", user.id, source_summary=ip_summary
                )
        if invalid or user is None or token is None:
            raise unauthorized("AUTH_INVALID_CREDENTIALS", "用户名或密码无效")
        return user, token, max_age

    def register(
        self,
        session: Session,
        username: str,
        password: str,
        display_name: str | None,
        user_agent: str | None,
        ip_summary: str | None,
    ) -> tuple[User, str, int]:
        username = validate_username(username)
        validate_password(password)
        display_name = _normalize_display_name(display_name, username)
        normalized = normalize_username(username)
        try:
            with session.begin():
                if self.repository.by_username(session, normalized) is not None:
                    raise conflict("USERNAME_TAKEN", "该用户名已被使用")
                user = User(
                    username=username,
                    username_norm=normalized,
                    display_name=display_name,
                    password_hash=hash_password(password, self.settings.pbkdf2_iterations),
                    role="user",
                    status="active",
                    must_change_password=False,
                    password_changed_at=utc_now(),
                )
                session.add(user)
                session.flush()
                token, max_age = self._issue_session(session, user, user_agent, ip_summary)
                self.audit.record(
                    session,
                    user,
                    "auth.register",
                    "user",
                    user.id,
                    source_summary=ip_summary,
                )
        except IntegrityError as exc:
            raise conflict("USERNAME_TAKEN", "该用户名已被使用") from exc
        return user, token, max_age

    def _issue_session(
        self,
        session: Session,
        user: User,
        user_agent: str | None,
        ip_summary: str | None,
    ) -> tuple[str, int]:
        token, token_hash = create_session_token()
        now = utc_now()
        expires_at = now + timedelta(seconds=self.settings.session_ttl_seconds)
        session.add(
            SessionRecord(
                user_id=user.id,
                token_hash=token_hash,
                last_seen_at=now,
                expires_at=expires_at,
                user_agent=user_agent[:256] if user_agent else None,
                ip_summary=ip_summary[:64] if ip_summary else None,
            )
        )
        user.last_login_at = now
        return token, self.settings.session_ttl_seconds

    def resolve(self, session: Session, token: str | None) -> Principal:
        if not token:
            raise unauthorized()
        with session.begin():
            record = self.repository.session_by_hash(session, hash_session_token(token))
            if record is None:
                raise unauthorized()
            now = utc_now()
            if record.revoked_at is not None or ensure_utc(record.expires_at) <= now:
                if record.revoked_at is None:
                    record.revoked_at = now
                    record.revoke_reason = "expired"
                raise unauthorized()
            user = self.repository.by_id(session, record.user_id)
            if user is None or user.status != "active":
                record.revoked_at = now
                record.revoke_reason = "user_disabled"
                raise unauthorized()
            if (now - _as_utc(record.last_seen_at)).total_seconds() >= 60:
                record.last_seen_at = now
            return Principal(user, record)

    def logout(self, session: Session, principal: Principal) -> None:
        with session.begin():
            record = session.get(SessionRecord, principal.session.id)
            if record and record.revoked_at is None:
                record.revoked_at = utc_now()
                record.revoke_reason = "logout"
            self.audit.record(session, principal.user, "auth.logout", "user", principal.user.id)

    def change_password(
        self, session: Session, principal: Principal, current_password: str, new_password: str
    ) -> None:
        if not verify_password(current_password, principal.user.password_hash):
            raise unauthorized("AUTH_INVALID_CREDENTIALS", "当前密码无效")
        validate_password(new_password)
        with session.begin():
            user = session.get(User, principal.user.id)
            if user is None:
                raise unauthorized()
            user.password_hash = hash_password(new_password, self.settings.pbkdf2_iterations)
            user.password_changed_at = utc_now()
            user.must_change_password = False
            session.execute(
                update(SessionRecord)
                .where(
                    SessionRecord.user_id == user.id,
                    SessionRecord.id != principal.session.id,
                    SessionRecord.revoked_at.is_(None),
                )
                .values(revoked_at=utc_now(), revoke_reason="password_changed")
            )
            self.audit.record(session, user, "auth.change_password", "user", user.id)

    def list_users(
        self, session: Session, page: int, page_size: int, role: str | None, status: str | None
    ) -> dict[str, Any]:
        result = self.repository.list(session, page, page_size, role, status)
        return {**result.as_dict(), "items": [user_dict(user) for user in result.items]}

    def create_user(
        self,
        session: Session,
        actor: User,
        username: str,
        display_name: str,
        password: str,
        role: str,
        must_change_password: bool,
    ) -> dict[str, Any]:
        username = validate_username(username)
        validate_password(password)
        with session.begin():
            normalized = normalize_username(username)
            if self.repository.by_username(session, normalized):
                raise conflict("DUPLICATE_CONTENT", "用户名已存在")
            user = User(
                username=username,
                username_norm=normalized,
                display_name=display_name,
                password_hash=hash_password(password, self.settings.pbkdf2_iterations),
                role=role,
                must_change_password=must_change_password,
                password_changed_at=utc_now(),
            )
            session.add(user)
            session.flush()
            self.audit.record(
                session, actor, "users.create", "user", user.id, details={"role": role}
            )
            return user_dict(user)

    def get_user(self, session: Session, user_id: str) -> dict[str, Any]:
        user = self.repository.by_id(session, user_id)
        if user is None:
            raise not_found("用户")
        return user_dict(user)

    def patch_user(
        self,
        session: Session,
        actor: User,
        user_id: str,
        changes: dict[str, Any],
    ) -> dict[str, Any]:
        with session.begin():
            user = self.repository.by_id(session, user_id)
            if user is None:
                raise not_found("用户")
            removes_admin = user.role == "admin" and (
                ("role" in changes and changes["role"] != "admin")
                or changes.get("status") == "disabled"
            )
            if removes_admin and self.repository.active_admin_count(session, user.id) == 0:
                raise conflict("TASK_STATE_CONFLICT", "不能停用或降级最后一个有效管理员")
            previous = {"role": user.role, "status": user.status}
            for field, value in changes.items():
                setattr(user, field, value)
            if user.role != previous["role"] or user.status != previous["status"]:
                self._revoke_sessions(session, user.id, "account_security_changed")
            self.audit.record(
                session,
                actor,
                "users.patch",
                "user",
                user.id,
                details={"before": previous, "after": changes},
            )
            return user_dict(user)

    def reset_password(
        self, session: Session, actor: User, user_id: str, temporary_password: str
    ) -> None:
        validate_password(temporary_password)
        with session.begin():
            user = self.repository.by_id(session, user_id)
            if user is None:
                raise not_found("用户")
            user.password_hash = hash_password(temporary_password, self.settings.pbkdf2_iterations)
            user.password_changed_at = utc_now()
            user.must_change_password = True
            self._revoke_sessions(session, user.id, "password_reset")
            self.audit.record(session, actor, "users.password_reset", "user", user.id)

    def revoke_sessions(self, session: Session, actor: User, user_id: str) -> None:
        with session.begin():
            user = self.repository.by_id(session, user_id)
            if user is None:
                raise not_found("用户")
            self._revoke_sessions(session, user.id, "explicit_revoke")
            self.audit.record(session, actor, "users.sessions_revoke", "user", user.id)

    def create_initial_admin(
        self, session: Session, username: str, display_name: str, password: str
    ) -> User:
        username = validate_username(username)
        validate_password(password)
        with session.begin():
            if self.repository.active_admin_count(session) > 0:
                raise conflict("DUPLICATE_CONTENT", "有效管理员已存在")
            normalized = normalize_username(username)
            if self.repository.by_username(session, normalized):
                raise conflict("DUPLICATE_CONTENT", "用户名已存在")
            user = User(
                username=username,
                username_norm=normalized,
                display_name=display_name,
                password_hash=hash_password(password, self.settings.pbkdf2_iterations),
                role="admin",
                status="active",
                must_change_password=False,
                password_changed_at=utc_now(),
            )
            session.add(user)
            session.flush()
            self.audit.record(session, user, "users.initial_admin_create", "user", user.id)
            return user

    def _get_dummy_hash(self) -> str:
        if self._dummy_hash is None:
            self._dummy_hash = hash_password(
                secrets.token_urlsafe(24) + "a1", self.settings.pbkdf2_iterations
            )
        return self._dummy_hash

    @staticmethod
    def _revoke_sessions(session: Session, user_id: str, reason: str) -> None:
        session.execute(
            update(SessionRecord)
            .where(SessionRecord.user_id == user_id, SessionRecord.revoked_at.is_(None))
            .values(revoked_at=utc_now(), revoke_reason=reason)
        )


def _normalize_display_name(value: str | None, username: str) -> str:
    display_name = (value or "").strip()
    if not display_name:
        return username
    if len(display_name) > 128:
        raise bad_request("VALIDATION_ERROR", "显示名称不能超过128个字符")
    return display_name


def user_dict(user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role,
        "status": user.status,
        "must_change_password": user.must_change_password,
        "password_changed_at": isoformat(user.password_changed_at),
        "last_login_at": isoformat(user.last_login_at),
        "created_at": isoformat(user.created_at),
        "updated_at": isoformat(user.updated_at),
    }


def _as_utc(value: Any) -> Any:
    if value.tzinfo is None:
        from datetime import UTC

        return value.replace(tzinfo=UTC)
    return value