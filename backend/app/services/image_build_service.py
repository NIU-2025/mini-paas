"""Shared planning, approval and idempotent enqueue for both entry points."""
from app.services.system_logs import observe as observe_event
import json
from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import select

from app.core.config import settings
from app.models import ContainerImage, ImageBuildTask, OperationAudit, Role, User, user_roles
from app.services.image_build_fingerprint import fingerprint, image_ref
from app.services.image_build_registry import BuildError, inspect_image
from app.services.image_build_spec_service import resolve
from app.services.operation_service import payload_hash, prepare_operation


def now():
    return datetime.utcnow()


def require_builder(db, user):
    if not settings.image_build_enabled:
        raise BuildError('镜像构建尚未启用')
    # 检查用户是否为管理员
    authorized = db.scalar(select(User.id).join(user_roles, user_roles.c.user_id == User.id)
        .join(Role, user_roles.c.role_id == Role.id).where(User.id == user.id, User.status == 'active',
        Role.role_code == 'admin').with_for_update(read=True))
    if authorized is None:
        raise BuildError('仅管理员可以操作构建任务')

# 获取任务信息
def task_info(task, detail=False):
    result = {name: getattr(task, name) for name in (
        'id', 'created_by', 'creator', 'source', 'status', 'operation_id', 'build_fingerprint',
        'target_image_ref', 'image_digest', 'container_image_id', 'auto_enable', 'attempt_count',
        'error_code', 'error_message', 'created_at', 'started_at', 'finished_at', 'job_name')}
    result.update(display_name=task.build_spec['metadata']['display_name'], base=task.resolved_spec['base'])
    if detail:
        result.update(build_spec=task.build_spec, resolved_spec=task.resolved_spec, scan_result=task.scan_result)
    return result


def snapshot(task):
    r = task.resolved_spec
    preview = {key: r[key] for key in ('base', 'base_ref', 'platform', 'packages', 'ssh', 'python',
        'node', 'steps', 'pip_source', 'npm_source', 'apt_sources', 'node_ref', 'uv_ref', 'builder',
        'policy', 'dependencies') if key in r}
    preview.update(task.build_spec['metadata'], build_fingerprint=task.build_fingerprint,
                   target_image_ref=task.target_image_ref, existing_digest=task.image_digest,
                   task_id=task.id)
    return {'build_preview': preview, 'resource_name': preview['display_name'],
            'namespace': settings.build_namespace, 'plan_hash': payload_hash([task.build_spec, r])}


def policy():
    return {'cpu': settings.build_cpu, 'memory': settings.build_memory, 'disk': settings.build_storage,
            'timeout': settings.build_timeout_seconds, 'block_critical': settings.build_block_critical,
            'scanner': settings.build_scanner, 'registry': settings.registry_image_prefix,
            'api': settings.registry_api_url, 'namespace': settings.build_namespace}


def context_for(resolved):
    from app.services.image_build_executor import render
    files = render(resolved)
    if sum(len(value.encode()) for value in files.values()) > settings.build_context_limit:
        raise BuildError('构建上下文超过平台限制，请减少依赖或自定义步骤')
    return files


def check_plan(task, op):
    from app.schemas.image_build import BuildSpec
    BuildSpec.model_validate(task.build_spec)
    locked = task.resolved_spec
    inputs = {k: v for k, v in locked.items() if k not in ('dockerfile', 'policy', 'dependencies')}
    if (op.operation_id != task.operation_id or op.action_type != 'image_build' or
            op.actor_user_id != task.created_by or op.resource_id != task.id or
            payload_hash(op.request_payload) != op.payload_hash or snapshot(task) != op.request_payload or
            locked['policy'] != policy() or locked['builder'] != settings.build_image or
            task.auto_enable != task.build_spec['metadata']['auto_enable'] or
            fingerprint(inputs, context_for(inputs)) != task.build_fingerprint):
        raise BuildError('构建方案或策略已变化，请重新预览并确认')


def busy(db, fp):
    return db.scalar(select(ImageBuildTask).where(ImageBuildTask.active_fingerprint == fp).with_for_update())

#在真正创建构建任务之前，准备并检查镜像构建所需的信息：解析配置、计算内容指纹、检查是否已有可复用镜像；
# 如果没有，就为新镜像挑选一个目标地址。
@observe_event('build', None, success='completed')
def prepare_inputs(db, spec):
    if not settings.image_build_enabled:
        raise BuildError('镜像构建尚未启用')
    resolved = resolve(spec)
    files = context_for(resolved)
    fp = fingerprint(resolved, files)
    existing = db.scalar(select(ContainerImage).where(ContainerImage.build_fingerprint == fp))
    if existing:
        digest = inspect_image(existing.image_ref, fp, resolved['ssh'])
        if not digest or existing.image_digest != digest:
            raise BuildError('已登记镜像与仓库不一致，请检查 Digest')
        return {'result': 'reusable', 'image_id': existing.id, 'target_image_ref': existing.image_ref,
                'is_active': existing.is_active, 'build_fingerprint': fp, 'image_digest': digest}
    for length in (12, 20, 32, 64): # 尝试不同长度的镜像标签，确保唯一性
        target = image_ref(resolved, fp, length)
        if not db.scalar(select(ContainerImage.id).where(
                ContainerImage.image_ref.startswith(target.rsplit(':', 1)[0] + ':', autoescape=True))):
            break
    else:
        raise BuildError('无法分配唯一镜像地址')
    digest = inspect_image(target, fp, resolved['ssh'])
    return {'resolved': resolved, 'files': files, 'fp': fp, 'target': target, 'digest': digest}


def plan(db, user, spec, *, run=None, call_id=None, inputs=None):
    """Caller commits this transaction. Never create Kubernetes resources here."""
    inputs = inputs or prepare_inputs(db, spec)
    if inputs.get('result') == 'reusable':
        require_builder(db, user)
        return inputs
    resolved, files = inputs['resolved'], inputs['files']
    fp, target, digest = inputs['fp'], inputs['target'], inputs['digest']
    require_builder(db, user)
    active = busy(db, fp)
    if active:
        return {'result': 'building', 'task': task_info(active)}
    if db.scalar(select(ContainerImage.id).where(ContainerImage.build_fingerprint == fp).with_for_update()):
        raise BuildError('该镜像刚刚完成登记，请刷新列表')
    npm = json.loads(resolved.get('npm_lock') or '{}').get('packages', {})
    deps = [line.split()[0] for line in resolved.get('requirements', '').splitlines() if '==' in line]
    deps += [name + '@' + item['version'] for name, item in npm.items() if name]
    if len(json.dumps(deps)) > 48000: # 超过 48KB 的依赖清单无法完整展示审批方案
        raise BuildError('依赖清单过大，无法完整展示审批方案，请减少依赖')
    resolved.update(policy=policy(), dependencies=deps,
                    dockerfile=files['Dockerfile'].replace('__FINGERPRINT__', fp))
    params = spec.model_dump()
    metadata = params['metadata']
    metadata['display_name'] = metadata['display_name'] or resolved['base'] + ' 开发环境'
    task = ImageBuildTask(created_by=user.id, creator=user.username, source='agent' if run else 'ui',
        operation_id=str(uuid4()), build_spec=params, resolved_spec=resolved, build_fingerprint=fp,
        active_fingerprint=fp, target_image_ref=target, image_digest=digest,
        status='awaiting_approval', auto_enable=metadata['auto_enable'])
    db.add(task)
    db.flush()
    data = snapshot(task)
    if run:
        op = prepare_operation(db, user=user, run=run, tool_call_id=call_id, action='image_build',
            payload=data, resource_name=data['resource_name'], namespace=settings.build_namespace,
            ttl_seconds=settings.agent_approval_ttl_seconds)
        task.operation_id = op.operation_id
        op.resource_id = task.id
        run.graph_version = 'phase4-v1'
    else:
        op = OperationAudit(operation_id=task.operation_id, actor_user_id=user.id, target_user_id=user.id,
            actor_name_snapshot=user.username, target_name_snapshot=user.username, source='ui',
            action_type='image_build', resource_type='image_build', resource_id=task.id,
            resource_name=data['resource_name'], namespace_snapshot=settings.build_namespace,
            request_payload=data, payload_hash=payload_hash(data), approval_status='pending',
            execution_status='pending', expires_at=now() + timedelta(seconds=settings.agent_approval_ttl_seconds))
        db.add(op)
    op.actor_role_snapshot = 'admin'
    db.flush()
    return {'result': 'new_build', 'task': task_info(task), 'preview': data['build_preview'],
            'expires_at': op.expires_at, 'operation_id': op.operation_id}


def get_task(db, task_id, lock=False):
    task = db.get(ImageBuildTask, task_id, with_for_update=lock or None, populate_existing=lock)
    if task is None:
        raise BuildError('构建任务不存在')
    return task


@observe_event('build', None, success='completed')
def enqueue(db, user, op, *, retry=False):
    require_builder(db, user)
    task = get_task(db, op.resource_id, True)
    if (task.created_by != user.id or op.approval_status != 'approved' or op.approved_by_user_id != user.id
            or op.operation_id != task.operation_id):
        raise BuildError('审批与构建任务不匹配')
    if retry:
        if task.status != 'failed' or not task.cleaned_at or task.attempt_count >= settings.build_max_attempts:
            raise BuildError('仅可重试已清理且未超过重试上限的失败任务')
        if busy(db, task.build_fingerprint) or db.scalar(select(ContainerImage.id).where(
                ContainerImage.build_fingerprint == task.build_fingerprint)):
            raise BuildError('相同镜像已登记或正在构建')
        task.image_digest = op.request_payload['build_preview']['existing_digest']
    elif op.intent_committed_at:
        return task
    elif task.status != 'awaiting_approval' or op.expires_at <= now():
        raise BuildError('确认已过期或任务状态已变化')
    check_plan(task, op)
    task.active_fingerprint = task.build_fingerprint
    task.status = 'queued'
    task.attempt_count += 1
    task.cleaned_at = task.finished_at = task.started_at = task.job_name = None
    task.error_code = task.error_message = task.scan_result = None
    task.log_tail = None
    op.execution_status = 'accepted'
    op.started_at = op.intent_committed_at = now()
    op.finished_at = op.error_code = None
    op.result_summary = f'镜像构建任务 #{task.id} 已排队'
    return task


@observe_event('build', None, success='completed')
def decide(db, user, task_id, action, operation_id):
    op = db.scalar(select(OperationAudit).where(OperationAudit.operation_id == operation_id,
        OperationAudit.action_type == 'image_build', OperationAudit.resource_id == task_id,
        OperationAudit.actor_user_id == user.id).with_for_update())
    if not op:
        raise BuildError('无权操作此构建任务')
    if action == 'retry':
        return enqueue(db, user, op, retry=True)
    if action not in ('confirm', 'reject'):
        raise BuildError('未知构建操作')
    if op.source != 'ui':
        raise BuildError('请通过 AI 助手原确认卡片进行审批')
    require_builder(db, user)
    decision = 'approved' if action == 'confirm' else 'rejected'
    task = get_task(db, task_id, True)
    if op.approval_status == decision:
        return task
    if op.approval_status != 'pending' or task.status != 'awaiting_approval' or op.expires_at <= now():
        raise BuildError('确认已过期或任务状态已变化')
    op.decision_at = now()
    op.approval_status = decision
    op.approved_by_user_id = user.id
    if decision == 'approved':
        op.approved_at = now()
        return enqueue(db, user, op)
    op.execution_status = 'cancelled'
    task.status = 'rejected'
    task.active_fingerprint = None
    task.finished_at = op.finished_at = now()
    return task
