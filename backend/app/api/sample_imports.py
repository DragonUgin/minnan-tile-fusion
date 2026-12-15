from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Header, Query, Response, UploadFile

from app.api.deps import Admin, Database, get_import_service
from app.core.responses import operation_success, success
from app.schemas.samples import ImportCancelRequest, ImportCommitRequest, ImportValidateRequest
from app.services.sample_imports import SampleImportService

router = APIRouter(prefix="/sample-imports", tags=["sample-imports"])


@router.post("/mappings")
def upload_mapping(
    admin: Admin,
    session: Database,
    service: Annotated[SampleImportService, Depends(get_import_service)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
    file: UploadFile = File(...),
    mapping_format: Literal["csv", "json"] = Form(...),
) -> Response:
    result = service.upload_mapping(
        session, admin.user, file.file, file.filename, mapping_format, idempotency_key
    )
    return operation_success(result)


@router.post("/validate")
def validate_import(
    payload: ImportValidateRequest,
    admin: Admin,
    session: Database,
    service: Annotated[SampleImportService, Depends(get_import_service)],
) -> Response:
    return success(service.validate(session, admin.user, payload), 201)


@router.get("/{batch_id}")
def get_import(
    batch_id: UUID,
    admin: Admin,
    session: Database,
    service: Annotated[SampleImportService, Depends(get_import_service)],
) -> Response:
    return success(service.get(session, str(batch_id)))


@router.get("/{batch_id}/issues")
def get_import_issues(
    batch_id: UUID,
    admin: Admin,
    session: Database,
    service: Annotated[SampleImportService, Depends(get_import_service)],
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    severity: Literal["error", "warning"] | None = None,
) -> Response:
    return success(service.issues(session, str(batch_id), page, page_size, severity))


@router.post("/{batch_id}/commit")
def commit_import(
    batch_id: UUID,
    payload: ImportCommitRequest,
    admin: Admin,
    session: Database,
    service: Annotated[SampleImportService, Depends(get_import_service)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
) -> Response:
    result = service.commit(
        session,
        admin.user,
        str(batch_id),
        payload.validation_request_hash,
        payload.expected_lock_version,
        idempotency_key,
    )
    return operation_success(result)


@router.post("/{batch_id}/cancel")
def cancel_import(
    batch_id: UUID,
    payload: ImportCancelRequest,
    admin: Admin,
    session: Database,
    service: Annotated[SampleImportService, Depends(get_import_service)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
) -> Response:
    result = service.cancel(
        session, admin.user, str(batch_id), payload.expected_lock_version, idempotency_key
    )
    return operation_success(result)