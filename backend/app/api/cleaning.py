from fastapi import APIRouter, File, Form, UploadFile

from app.api.deps import Admin
from app.cleaning.v2 import compare_cleaning
from app.core.responses import success

router = APIRouter(prefix="/cleaning", tags=["cleaning"])


@router.post("/compare")
def compare_cleaning_endpoint(
    admin: Admin,
    file: UploadFile = File(...),
    clean_mode: str = Form("manual"),
    quad: str | None = Form(None),
) -> dict:
    """legacy vs v2 双跑；仅管理员/复核员可用，不改变主链。"""
    import json

    image_bytes = file.file.read()
    quad_norm = json.loads(quad) if quad else None
    return success(compare_cleaning(image_bytes, quad_norm, clean_mode=clean_mode))