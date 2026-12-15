from typing import Any

from fastapi.responses import JSONResponse

from app.core.errors import AppError
from app.core.logging import request_id_context
from app.services.idempotency import OperationResult


def current_request_id() -> str:
    return request_id_context.get()


def success(
    data: Any, status_code: int = 200, headers: dict[str, str] | None = None
) -> JSONResponse:
    return JSONResponse(
        {"data": data, "request_id": current_request_id()},
        status_code=status_code,
        headers=headers,
    )


def failure(error: AppError) -> JSONResponse:
    return JSONResponse(
        {
            "error": {
                "code": error.code,
                "message": error.message,
                "details": error.details,
            },
            "request_id": current_request_id(),
        },
        status_code=error.status_code,
    )


def operation_success(result: OperationResult) -> JSONResponse:
    headers = {"Idempotent-Replay": "true"} if result.replay else None
    return success(result.data, result.status_code, headers)