import re
from pydantic import BaseModel, ConfigDict, Field, field_validator
from app.core.config import settings
from app.core.instance_options import resource_bounds


class InstanceRecreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    ssh_enabled: bool = Field(default=False, strict=True)
    image_id: int = Field(gt=0, strict=True)
    cpu_millicores: int = Field(strict=True)
    memory_mib: int = Field(strict=True)
    storage_gib: int = Field(strict=True)

    @field_validator('cpu_millicores', 'memory_mib', 'storage_gib')
    @classmethod
    def valid_option(cls, value, info):
        minimum, maximum = resource_bounds(settings)[info.field_name]
        if not minimum <= value <= maximum:
            raise ValueError('规格不在允许范围内')
        return value


class InstanceCreate(InstanceRecreate):
    name: str = Field(min_length=1, max_length=40)

    @field_validator('name')
    @classmethod
    def valid_name(cls, value):
        if not re.fullmatch(r'[a-z0-9](?:[-a-z0-9]*[a-z0-9])?', value):
            raise ValueError('实例名称必须符合 DNS-1123 格式')
        return value
