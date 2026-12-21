import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.services.monitoring.log_sanitizer import redact


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class BaseImage(Strict):
    name: Literal['ubuntu', 'debian', 'alpine', 'python', 'cuda'] = 'ubuntu'
    version: str | None = Field(None, pattern=r'^[a-z0-9][a-z0-9._-]{0,63}$')


class Features(Strict):
    ssh: bool = False


class Metadata(Strict):
    display_name: str | None = Field(None, min_length=1, max_length=100)
    description: str | None = Field(None, max_length=500)
    auto_enable: bool = False


class Runtime(Strict):
    name: Literal['python', 'node']
    version: str | None = Field(None, pattern=r'^[0-9]{1,2}(\.[0-9]{1,3}){0,2}$')


class Dependency(Strict):
    name: str = Field(pattern=r'^(@[A-Za-z0-9_-]+/)?[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$', max_length=128)
    version: str | None = Field(None, pattern=r'^[0-9][A-Za-z0-9._+-]{0,63}$')


class ShellStep(Strict):
    name: str = Field(min_length=1, max_length=100)
    shell: Literal['sh', 'bash'] = 'bash'
    run: str = Field(min_length=1, max_length=4096)
    timeout_seconds: int = Field(300, ge=1, le=900)

    @field_validator('run')
    @classmethod
    def check_command(cls, command):
        if (not command.strip() or redact(command) != command or
                re.search(r'(?i)[\x00-\x08\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]|docker\.sock|'
                          r'/var/run/secrets|/proc/|/sys/|/dev/|/run/secrets|\.kube/|\.docker/|'
                          r'\b(mount|nsenter|unshare|kubectl|docker|buildctl|sudo|chroot|privileged)\b|'
                          r'--(password|token|secret|api-key)\b|https?://[^/\s]*@', command)):
            raise ValueError('自定义步骤包含凭据、控制字符或受限操作')
        return command


Package = Annotated[str, Field(pattern=r'^[a-z0-9][a-z0-9.+-]{0,79}(=[A-Za-z0-9.+:~_-]{1,100})?$')]

# 镜像构建规范，用于描述构建一个镜像所需的基础镜像、系统包、运行时、依赖、构建步骤等信息。
class BuildSpec(Strict):
    schema_version: Literal['1'] = '1' # 版本号
    base_image: BaseImage = Field(default_factory=BaseImage) # 基础镜像
    target_platform: Literal['linux/amd64'] = 'linux/amd64' # 目标平台
    features: Features = Field(default_factory=Features) # 功能特性
    system_packages: list[Package] = Field(default_factory=list, max_length=60) # 系统包列表
    runtimes: list[Runtime] = Field(default_factory=list, max_length=2)
    python_packages: list[Dependency] = Field(default_factory=list, max_length=32)
    npm_packages: list[Dependency] = Field(default_factory=list, max_length=32)
    custom_steps: list[ShellStep] = Field(default_factory=list, max_length=8)
    metadata: Metadata = Field(default_factory=Metadata)

    @model_validator(mode='after')
    def validate_spec(self):
        for values in (self.runtimes, self.python_packages, self.npm_packages):
            if len({item.name.lower() for item in values}) != len(values):
                raise ValueError('运行时或依赖名称重复')
        if any('/' in item.name or item.name.endswith(('.', '_', '-')) for item in self.python_packages):
            raise ValueError('Python 包名称无效')
        for value in [self.metadata.display_name, self.metadata.description, *(s.name for s in self.custom_steps)]:
            if value and (redact(value) != value or not value.strip() or any(ord(c) < 32 for c in value)):
                raise ValueError('名称或描述包含敏感信息或控制字符')
        return self
