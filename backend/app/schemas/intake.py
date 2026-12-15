from pydantic import Field

from app.schemas.common import StrictModel


class IntakeDraftApproveRequest(StrictModel):
    proposed_code: str | None = Field(default=None, max_length=64)
    proposed_name: str | None = Field(default=None, max_length=128)
    description: str | None = Field(default=None, max_length=2000)


class IntakeDraftRejectRequest(StrictModel):
    reason: str | None = Field(default=None, max_length=2000)