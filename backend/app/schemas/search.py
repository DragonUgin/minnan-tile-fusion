from pydantic import Field

from app.schemas.common import StrictModel


class TextSearchRequest(StrictModel):
    query: str = Field(min_length=1, max_length=200)
    top_k: int = Field(default=8, ge=1, le=50)