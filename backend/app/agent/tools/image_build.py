from pydantic import Field

from app.agent.tools.registry import Tool
from app.schemas.image_build import BuildSpec, Strict
from app.services.image_build_service import get_task, task_info
from app.services.image_build_spec_service import capabilities


class TaskInput(Strict):
    task_id: int = Field(gt=0)


class LogInput(TaskInput):
    tail_lines: int = Field(default=50, ge=1, le=200)


def get_status(db, user, args):
    task = get_task(db, args.task_id)
    result = task_info(task)
    if task.scan_result:
        result['scan'] = {key: task.scan_result[key] for key in ('high', 'critical')}
    return result


def get_logs(db, user, args):
    task = get_task(db, args.task_id)
    return {'task_id': task.id, 'status': task.status,
            'log_tail': '\n'.join((task.log_tail or '').splitlines()[-args.tail_lines:])[-6000:]}


def register(registry, empty_schema, write_handler, enable_writes, *, enabled=True):
    admin = frozenset({'admin'})
    for name, description, schema, handler in [
        ('list_image_build_capabilities', '查询平台镜像构建能力和可用版本', empty_schema,
         lambda db, user, args: capabilities()),
        ('get_image_build_status', '查询构建任务状态、登记结果和扫描摘要', TaskInput, get_status),
        ('get_image_build_logs', '查询构建任务的脱敏日志', LogInput, get_logs),
    ]:
        registry.register(Tool(name, description, schema, handler, admin, resource_scope='platform', enabled=enabled))
    registry.register(Tool('prepare_image_build', '预览开发镜像 BuildSpec 并请求管理员确认构建',
        BuildSpec, write_handler, admin, resource_scope='platform', enabled=enable_writes and enabled,
        risk_level='write', requires_approval=True))
