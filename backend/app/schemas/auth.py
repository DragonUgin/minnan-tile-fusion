from typing import Literal

from pydantic import Field, model_validator

from app.schemas.common import StrictModel


class LoginRequest(StrictModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class RegisterRequest(StrictModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=12, max_length=128)
    display_name: str | None = Field(default=None, max_length=128)


class ChangePasswordRequest(StrictModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=12, max_length=128)


class UserCreateRequest(StrictModel):
    username: str = Field(min_length=3, max_length=64)
    display_name: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=12, max_length=128)
    role: Literal["admin", "reviewer", "user"] = "user"
    must_change_password: bool = True


class UserPatchRequest(StrictModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=128)
    role: Literal["admin", "reviewer", "user"] | None = None
    status: Literal["active", "disabled"] | None = None

    @model_validator(mode="after")
    def require_change(self) -> "UserPatchRequest":
        if self.display_name is None and self.role is None and self.status is None:
            raise ValueError("at least one field is required")
        return self


class PasswordResetRequest(StrictModel):
    temporary_password: str = Field(min_length=12, max_length=128)