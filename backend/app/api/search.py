from fastapi import APIRouter, Response

from app.api.deps import Authenticated
from app.core.responses import success
from app.schemas.search import TextSearchRequest
from app.services import text_search as text_search_service

router = APIRouter(tags=["search"])


@router.post("/search/text")
def search_by_text(payload: TextSearchRequest, principal: Authenticated) -> Response:
    return success(text_search_service.search_text(payload.query, payload.top_k))