import base64
import hashlib
import hmac
import re
import secrets
from datetime import UTC, datetime
from typing import Any

from app.core.errors import bad_request

PASSWORD_HASH_ALGORITHM = "pbkdf2-sha256"  # noqa: S105 - 算法标识，不是口令
SESSION_COOKIE_NAME = "minnan_session"
_USERNAME_PATTERN = re.compile(r"^[\w.@-]{3,64}$", re.UNICODE)
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


def utc_now() -> datetime:
    return datetime.now(UTC)


def ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def isoformat(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def normalize_username(username: str) -> str:
    return username.strip().casefold()


def validate_username(username: str) -> str:
    normalized = username.strip()
    if not _USERNAME_PATTERN.fullmatch(normalized):
        raise bad_request("VALIDATION_ERROR", "用户名须为3至64位字母、数字或 ._@- 字符")
    return normalized


def validate_password(password: str) -> None:
    if len(password) < 12 or len(password) > 128:
        raise bad_request("VALIDATION_ERROR", "密码长度须为12至128个字符")
    if not any(character.isalpha() for character in password):
        raise bad_request("VALIDATION_ERROR", "密码必须包含字母")
    if not any(character.isdigit() for character in password):
        raise bad_request("VALIDATION_ERROR", "密码必须包含数字")
    if password.isspace():
        raise bad_request("VALIDATION_ERROR", "密码不能仅包含空白字符")


def hash_password(password: str, iterations: int) -> str:
    validate_password(password)
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations, 32)
    salt_text = base64.urlsafe_b64encode(salt).decode("ascii").rstrip("=")
    digest_text = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return f"${PASSWORD_HASH_ALGORITHM}${iterations}${salt_text}${digest_text}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        empty, algorithm, iterations_text, salt_text, digest_text = encoded.split("$", 4)
        if empty or algorithm != PASSWORD_HASH_ALGORITHM:
            return False
        iterations = int(iterations_text)
        if iterations < 10_000 or iterations > 10_000_000:
            return False
        salt = base64.urlsafe_b64decode(salt_text + "===")
        expected = base64.urlsafe_b64decode(digest_text + "===")
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt, iterations, len(expected)
        )
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def create_session_token() -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    return token, hash_session_token(token)


def hash_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def validate_sha256(value: str, field: str = "sha256") -> str:
    if not _SHA256_PATTERN.fullmatch(value):
        raise bad_request("VALIDATION_ERROR", f"{field}必须为64位小写SHA-256")
    return value


def sanitize_audit_value(value: Any) -> Any:
    sensitive = {"password", "token", "cookie", "authorization", "secret", "credential"}
    if isinstance(value, dict):
        return {
            key: sanitize_audit_value(item)
            for key, item in value.items()
            if not any(marker in key.casefold() for marker in sensitive)
        }
    if isinstance(value, list):
        return [sanitize_audit_value(item) for item in value]
    return value