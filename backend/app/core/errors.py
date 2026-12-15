from typing import Any


class AppError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


def bad_request(code: str, message: str, details: dict[str, Any] | None = None) -> AppError:
    return AppError(400, code, message, details)


def unauthorized(code: str = "AUTH_REQUIRED", message: str = "需要有效登录会话") -> AppError:
    return AppError(401, code, message)


def forbidden(message: str = "当前账号无权执行该操作") -> AppError:
    return AppError(403, "FORBIDDEN", message)


def not_found(resource: str = "资源") -> AppError:
    return AppError(404, "RESOURCE_NOT_FOUND", f"{resource}不存在或不可见")


def conflict(code: str, message: str, details: dict[str, Any] | None = None) -> AppError:
    return AppError(409, code, message, details)