from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator

PullPolicy = Literal['Always', 'IfNotPresent', 'Never']
StringArray = list[str] | None


class ImageCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    display_name: str = Field(min_length=1, max_length=100)
    image_ref: str = Field(min_length=1, max_length=512)
    description: str | None = Field(default=None, max_length=500)
    image_pull_policy: PullPolicy = 'IfNotPresent'
    startup_command: StringArray = Field(default=None, max_length=32)
    startup_args: StringArray = Field(default=None, max_length=32)
    is_active: bool = True
    ssh_supported: bool = False

    @field_validator('display_name')
    @classmethod
    def name_not_blank(cls, value):
        if value is None:
            return value
        if not value.strip():
            raise ValueError('名称不能为空')
        return value.strip()

    @field_validator('image_ref')
    @classmethod
    def image_ref_valid(cls, value):
        if value is None:
            return value
        if any(c.isspace() for c in value) or '://' in value or '@' in value and not value.split('@', 1)[1].startswith('sha256:'):
            raise ValueError('镜像地址格式无效')
        return value

    @field_validator('startup_command', 'startup_args')
    @classmethod
    def array_limits(cls, value):
        if value is not None and any(len(item) > 1024 for item in value):
            raise ValueError('启动参数过长')
        return value


class ImageUpdate(ImageCreate):
    display_name: str | None = Field(default=None, min_length=1, max_length=100)
    image_ref: str | None = Field(default=None, min_length=1, max_length=512)
    image_pull_policy: PullPolicy | None = None
    is_active: bool | None = None
    ssh_supported: bool | None = None
