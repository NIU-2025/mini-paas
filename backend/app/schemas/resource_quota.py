from pydantic import BaseModel, ConfigDict, Field


class QuotaUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    cpu_quota_millicores: int = Field(strict=True, gt=0, le=4294967295)
    memory_quota_mib: int = Field(strict=True, gt=0, le=4294967295)
    storage_quota_gib: int = Field(strict=True, gt=0, le=4294967295)
