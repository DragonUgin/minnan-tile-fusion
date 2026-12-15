from pydantic import Field

from app.schemas.common import StrictModel


class CleaningProviderUpdate(StrictModel):
    base_url: str = Field(min_length=1, max_length=500)
    model: str = Field(min_length=1, max_length=200)
    api_key: str | None = Field(default=None, max_length=512)
    thinking_enabled: bool = False


class CleaningProviderTest(CleaningProviderUpdate):
    pass