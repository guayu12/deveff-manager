from __future__ import annotations

from typing import Annotated, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.models.accounts import AccountRole

Username = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class AccountInput(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class LoginRequest(AccountInput):
    username: Username
    password: SecretStr = Field(min_length=1, max_length=256)


def valid_new_password(password: SecretStr) -> SecretStr:
    if not 8 <= len(password.get_secret_value()) <= 256:
        raise ValueError("新密码长度须为 8 至 256 个字符")
    return password


class ChangePasswordRequest(AccountInput):
    current_password: SecretStr = Field(min_length=1, max_length=256)
    new_password: SecretStr

    _validate_password = field_validator("new_password")(valid_new_password)


class AccountCreate(AccountInput):
    username: Username
    password: SecretStr
    role: AccountRole = "member"

    _validate_password = field_validator("password")(valid_new_password)


class AccountPatch(AccountInput):
    password: SecretStr | None = None
    role: AccountRole | None = None
    is_active: bool | None = None

    @model_validator(mode="after")
    def validate_fields(self) -> Self:
        for name in self.model_fields_set:
            if getattr(self, name) is None:
                raise ValueError("更新字段必须提供有效值")
        if self.password is not None:
            valid_new_password(self.password)
        return self


class SessionAccount(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    role: AccountRole


class AccountResponse(SessionAccount):
    is_active: bool
