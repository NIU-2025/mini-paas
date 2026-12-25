import re
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator
from app.core.config import settings

Name = Annotated[str, StringConstraints(min_length=1, max_length=253, pattern=r'^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$')]
Label = Annotated[str, StringConstraints(min_length=1, max_length=63, pattern=r'^[a-z0-9]([-a-z0-9]*[a-z0-9])?$')]
Amount = Annotated[int, Field(gt=0, le=100000000)]
IMAGE = re.compile(r'(?:(?:[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?\.)*[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?::(?P<port>[0-9]{1,5}))?/)?'
                   r'[a-z0-9]+(?:(?:[._/]|__|-+)[a-z0-9]+)*(?::[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127})?(?:@sha256:[a-f0-9]{64})?')


class Target(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    namespace: Label
    name: Name


class Container(Target):
    kind: Literal['Deployment', 'StatefulSet']
    container_name: Label
    container_type: Literal['container', 'init'] = 'container'


class Image(Container):
    image: str = Field(max_length=512)

    @field_validator('image')
    @classmethod
    def valid_image(cls, value):
        match = IMAGE.fullmatch(value)
        if not match or (match['port'] and not 0 < int(match['port']) <= 65535):
            raise ValueError('invalid image')
        return value


class Resources(Container):
    requests_cpu_m: Amount | None = None
    requests_memory_mib: Amount | None = None
    limits_cpu_m: Amount | None = None
    limits_memory_mib: Amount | None = None

    @model_validator(mode='after')
    def changes(self):
        fields = self.model_fields_set - set(Container.model_fields)
        if not fields or any(getattr(self, key) is None for key in fields):
            raise ValueError('positive quantities required')
        return self


class Scale(Target):
    kind: Literal['Deployment']
    replicas: int = Field(ge=0)

    @field_validator('replicas')
    @classmethod
    def ceiling(cls, value):
        if value > settings.agent_platform_replica_max:
            raise ValueError('replica limit exceeded')
        return value


class Schedule(Target):
    kind: Literal['CronJob']
    schedule: str = Field(max_length=128, pattern=r'^[0-9a-zA-Z*/,?-]+( +[0-9a-zA-Z*/,?-]+){4}$')

    @field_validator('schedule')
    @classmethod
    def check_fields(cls, value):
        # The Kubernetes API's cron parser is authoritative during both dry runs.
        for field, low, high, names in zip(value.split(), (0,0,1,1,0), (59,23,31,12,6),
                ('','','','jan feb mar apr may jun jul aug sep oct nov dec','sun mon tue wed thu fri sat')):
            for part in field.lower().split(','):
                base, sep, step = part.partition('/')
                if sep and (not step.isdigit() or int(step) < 1):
                    raise ValueError('invalid step')
                if base in ('*', '?'):
                    continue
                bounds = base.split('-')
                numbers = [int(x) if x.isdigit() else names.split().index(x) + low for x in bounds]
                if len(bounds) > 2 or not low <= numbers[0] <= numbers[-1] <= high:
                    raise ValueError('invalid cron field')
        return value


class Suspend(Target):
    kind: Literal['CronJob']
    suspend: bool


class DeletePod(Target):
    kind: Literal['Pod']
    uid: str = Field(pattern=r'^[A-Za-z0-9-]{1,128}$')


WRITES = {
    'prepare_controller_image_update': ('controller_image', Image, '申请修改指定容器镜像'),
    'prepare_controller_resource_update': ('controller_resources', Resources, '申请修改容器 CPU m、内存 MiB 申请量或上限'),
    'prepare_deployment_scale': ('deployment_scale', Scale, '申请调整 Deployment 副本数'),
    'prepare_cronjob_schedule_update': ('cronjob_schedule', Schedule, '申请修改 CronJob 五字段调度表达式'),
    'prepare_cronjob_suspend_update': ('cronjob_suspend', Suspend, '申请暂停或恢复 CronJob'),
    'prepare_abnormal_platform_pod_delete': ('platform_pod_delete', DeletePod, '申请删除当前异常的平台 Pod'),
}
ACTIONS = {action: name for name, (action, _, _) in WRITES.items()}


def scope(name):
    return 'platform_pod' if WRITES[name][1] is DeletePod else 'platform_controller'


def approval_only(*args):
    raise PermissionError('approval workflow required')
