from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator
from app.core.validation import normalize_email, validate_password, validate_username


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    account: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=1, max_length=128)


class EmailRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    email: EmailStr

    @field_validator('email', mode='before')
    @classmethod
    def normalize(cls, value):
        return normalize_email(value) if isinstance(value, str) else value


class RegisterRequest(EmailRequest):
    username: str
    code: str = Field(pattern=r'^\d{6}$')
    password: str

    @field_validator('username')
    @classmethod
    def username_valid(cls, value):
        return validate_username(value)

    @field_validator('password')
    @classmethod
    def password_valid(cls, value):
        return validate_password(value)


class ResetRequest(EmailRequest):
    code: str = Field(pattern=r'^\d{6}$')
    new_password: str

    @field_validator('new_password')
    @classmethod
    def password_valid(cls, value):
        return validate_password(value)
