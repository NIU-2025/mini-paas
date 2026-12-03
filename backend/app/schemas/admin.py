from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator
from app.core.validation import validate_password


class StatusUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    status: Literal['active', 'disabled']


class RoleUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    roles: list[str] = Field(min_length=1, max_length=2)


class PasswordUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str

    @field_validator('new_password')
    @classmethod
    def password_valid(cls, value):
        return validate_password(value)
