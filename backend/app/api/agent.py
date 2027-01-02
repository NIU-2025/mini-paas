from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4
from datetime import timezone
import asyncio
import json
import re
from fastapi import APIRouter, Depends, HTTPException, Query, Response, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from app.api.auth_dependencies import authenticated_user
from app.db.dependencies import get_db
from app.db.session import SessionLocal
from app.models import User
from app.models.agent import AgentConversation, AgentMemory, AgentMessage, AgentRun, OperationAudit, AgentToolExecution
from app.services.operation_service import operation_info
from app.agent.runs import begin_run, ConversationNotFound, RunConflict, utcnow
from app.agent import monitoring
from app.core.config import settings
from app.core.token_budget import BudgetError, count_text
from app.services.personal_model_config import ModelConfigError

router = APIRouter(prefix='/agent')


class ConversationCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: str = Field(default='新对话', min_length=1, max_length=128)


class ConversationUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: str | None = Field(default=None, min_length=1, max_length=128)
    status: str | None = None


def _owned(db, user, conversation_id, lock=False):
    query = select(AgentConversation).where(AgentConversation.id == conversation_id,
                                            AgentConversation.user_id == user.id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    conversation = db.scalars(query).first()
    if conversation is None:
        raise HTTPException(status_code=404, detail='对话不存在')
    return conversation


def _conversation_info(conversation):
    return {'id': conversation.id, 'title': conversation.title, 'status': conversation.status,
            'last_message_at': conversation.last_message_at, 'created_at': conversation.created_at,
            'updated_at': conversation.updated_at, 'active_run_id': conversation.active_run_id}


def _utc_time(value):
    if value is None:
        return None
    return (value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)).isoformat()


@router.post('/conversations', status_code=201)
def create_conversation(body: ConversationCreate, user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    title = body.title.strip()
    if not title:
        raise HTTPException(status_code=422, detail='标题不能为空')
    item = AgentConversation(id=str(uuid4()), user_id=user.id, title=title,
                             title_state='default' if title == '新对话' else 'manual', status='active')
    db.add(item)
    db.commit()
    db.refresh(item)
    return _conversation_info(item)


@router.get('/conversations')
def list_conversations(user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    items = db.scalars(select(AgentConversation).where(AgentConversation.user_id == user.id)
                       .order_by(AgentConversation.updated_at.desc()).limit(100)).all()
    return [_conversation_info(item) for item in items]


@router.patch('/conversations/{conversation_id}')
def update_conversation(conversation_id: str, body: ConversationUpdate, user: User = Depends(authenticated_user),
                        db: Session = Depends(get_db)):
    item = _owned(db, user, conversation_id, lock=True)
    if body.title is not None:
        title = body.title.strip()
        if not title:
            raise HTTPException(status_code=422, detail='标题不能为空')
        item.title = title
        item.title_state = 'manual'
    if body.status is not None:
        if body.status not in ('active', 'archived'):
            raise HTTPException(status_code=422, detail='对话状态无效')
        if body.status == 'archived' and item.active_run_id:
            raise HTTPException(status_code=409, detail='对话正在执行，请先取消')
        item.status = body.status
    db.commit()
    return _conversation_info(item)


@router.delete('/conversations/{conversation_id}', status_code=204)
def delete_conversation(conversation_id: str, user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    item = _owned(db, user, conversation_id, lock=True)
    if item.active_run_id:
        raise HTTPException(status_code=409, detail='对话正在执行，请先取消')
    db.delete(item)
    db.commit()
    return Response(status_code=204)


@router.get('/conversations/{conversation_id}/messages')
def list_messages(conversation_id: str, before_sequence: int | None = Query(None, gt=0),
                  limit: int = Query(100, ge=1, le=200), user: User = Depends(authenticated_user),
                  db: Session = Depends(get_db)):
    _owned(db, user, conversation_id)
    query = select(AgentMessage).where(AgentMessage.conversation_id == conversation_id)
    if before_sequence is not None:
        query = query.where(AgentMessage.sequence_no < before_sequence)
    messages = db.scalars(query.order_by(AgentMessage.sequence_no.desc()).limit(limit)).all()
    from app.knowledge.permission_service import visible
    from app.models.knowledge import KnowledgeDocument, KnowledgeVersion
    refs = {m.id: (m.message_metadata or {}).get('knowledge_sources', []) for m in messages}
    ids = {s['version_id'] for group in refs.values() for s in group}
    allowed = set(db.execute(visible(user).join(KnowledgeVersion,
        KnowledgeVersion.document_id == KnowledgeDocument.id).where(KnowledgeVersion.id.in_(ids))
        .with_only_columns(KnowledgeDocument.id, KnowledgeVersion.id)).all()) if ids else set()
    from app.evaluation.tables import Feedback
    from app.evaluation.api import eligible
    qualified = set(db.scalars(eligible().with_only_columns(AgentMessage.id).where(AgentMessage.id.in_(refs.keys()))))
    feedback = {r.message:r.data for r in db.scalars(select(Feedback).where(Feedback.message.in_(qualified), Feedback.owner==user.id))}
    def authorized(item):
        return all((s['doc_id'], s['version_id']) in allowed for s in refs[item.id])
    return [{'id': item.id, 'sequence_no': item.sequence_no, 'role': item.role, 'message_type': item.message_type,
             'content': item.content if authorized(item) else '关联知识已删除或访问权限发生变化。',
             'sources': refs[item.id] if authorized(item) else [],
             'can_feedback':item.id in qualified and authorized(item), 'feedback':feedback.get(item.id),
             'result_summary': (item.message_metadata or {}).get('result_summary') if authorized(item) else None,
             'message_status': item.message_status, 'created_at': _utc_time(item.created_at)}
            for item in reversed(messages)]


class DiagnoseTarget(BaseModel):
    model_config=ConfigDict(extra='forbid')
    kind:Literal['event','incident','alert','run']
    id:str=Field(min_length=1,max_length=64,pattern=r'^[a-zA-Z0-9_-]+$')


def validate_target(user_id,target):
    from app.models.system_logs import Event,Incident,Alert
    with SessionLocal() as db:
        user=db.get(User,user_id)
        if not user or user.status!='active' or not any(r.role_code=='admin' for r in user.roles):
            raise HTTPException(403,'仅管理员可发起日志诊断')
        model={'event':Event,'incident':Incident,'alert':Alert,'run':AgentRun}[target.kind]
        if not db.get(model,target.id):
            raise HTTPException(404,'诊断目标不存在或已过期')


class ChatRequest(BaseModel):
    diagnose_target:DiagnoseTarget|None=None
    model_config = ConfigDict(extra='forbid')
    request_id: UUID
    message: str = Field(min_length=1, max_length=16000)


def _conversation_owned(user_id, conversation_id):
    with SessionLocal() as db:
        return db.scalars(select(AgentConversation.id).where(AgentConversation.id == conversation_id,
                          AgentConversation.user_id == user_id)).first() is not None


def _prepare_run(user_id, conversation_id, request_id, message, version, diagnosing=False):
    with SessionLocal() as db:
        try:
            run, created = begin_run(db, user_id, conversation_id, request_id, message, None, version,
                personal_models=True)
            return run.id, run.status, created
        except Exception:
            db.rollback()
            raise


@router.post('/conversations/{conversation_id}/chat')
async def chat(conversation_id: str, body: ChatRequest, request: Request, user: User = Depends(authenticated_user)):
    user_id = user.id
    if not await run_in_threadpool(_conversation_owned, user_id, conversation_id):
        raise HTTPException(status_code=404, detail='对话不存在')
    message = body.message.strip()
    if not message:
        raise HTTPException(status_code=422, detail='消息不能为空')
    try:
        if count_text(message) > settings.internal_budget_user_tokens:
            raise HTTPException(status_code=422, detail='问题超过内部输入预算，请缩短后重试')
    except BudgetError as error:
        raise HTTPException(status_code=422, detail=error.public_message) from None
    from app.agent.prompts.manager import load_prompt
    from app.agent.chat import event_stream, start_chat
    from app.agent.tools.logs import TRIGGER
    target=body.diagnose_target
    if target:
        await run_in_threadpool(validate_target,user_id,target)
    diagnosing=bool(target or (TRIGGER.search(message) and any(r.role_code=='admin' for r in user.roles)))
    _, version = load_prompt()
    try:
        run_id, run_status, created = await run_in_threadpool(_prepare_run, user_id, conversation_id,
                                                              str(body.request_id), message, version, **({'diagnosing':True} if diagnosing else {}))
    except ConversationNotFound:
        raise HTTPException(status_code=404, detail='对话不存在') from None
    except RunConflict:
        raise HTTPException(status_code=409, detail='对话正在执行或请求冲突') from None
    except ModelConfigError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if not created:
        return JSONResponse({'run_id': run_id, 'status': run_status}, status_code=200)
    from app.agent.titles import start_title
    start_title(user_id, conversation_id, run_id, message)
    queue = asyncio.Queue()
    start_chat(user_id,conversation_id,run_id,queue,getattr(request.app.state,'checkpointer',None),**({'diagnose_target':target} if target else {}))
    return StreamingResponse(event_stream(queue), media_type='text/event-stream', headers={
        'Cache-Control': 'no-cache, no-transform', 'X-Accel-Buffering': 'no', 'Connection': 'keep-alive'})


def _owned_run(db, user, run_id, lock=False):
    query = select(AgentRun).where(AgentRun.id == run_id, AgentRun.user_id == user.id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    run = db.scalars(query).first()
    if run is None:
        raise HTTPException(status_code=404, detail='任务不存在')
    return run


@router.get('/metrics')
def personal_metrics(days: int = Query(7, ge=1, le=90), scope: Literal['period', 'all'] = 'period',
                     until: datetime | None = None, user: User = Depends(authenticated_user), db: Session = Depends(get_db), user_id: int | None = None):
    if user_id is not None and user_id != user.id:
        raise HTTPException(403, detail="无权访问")
    return monitoring.metrics(db, user.id, days, scope, until)


@router.get('/runs')
def personal_runs(page: int = Query(1, ge=1), page_size: int = Query(10, ge=1, le=100),
                  days: int = Query(7, ge=1, le=90), scope: Literal['period', 'all'] = 'period',
                  until: datetime | None = None, user: User = Depends(authenticated_user), db: Session = Depends(get_db), health: str | None = None, status: str | None = None, user_id: int | None = None):
    if user_id is not None and user_id != user.id:
        raise HTTPException(403, detail="无权访问")
    return monitoring.run_page(db, page, page_size, owner_id=user.id, days=days, scope=scope, until=until, health=health, status=status)


@router.get('/runs/{run_id}/diagnosis')
def run_diagnosis(run_id:str,user:User=Depends(authenticated_user),db:Session=Depends(get_db)):
    from app.services.system_logs import diagnosis
    return diagnosis(db,_owned_run(db,user,run_id))


@router.get('/runs/{run_id}/steps')
@router.get('/runs/{run_id}/model-calls')
def personal_steps(request: Request, run_id: str, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100),
                   user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    return monitoring.local_detail(db, _owned_run(db, user, run_id), page, page_size, request.url.path.endswith('/model-calls'), viewer=user)


def _trace_target(run_id: str, user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    return monitoring.trace_target(db, _owned_run(db, user, run_id))


@router.get('/runs/{run_id}/trace')
async def personal_trace(ids=Depends(_trace_target), cursor: str | None = Query(None, max_length=512)):
    return await monitoring.fetch_trace(ids, cursor)


@router.get('/runs/{run_id}')
def get_run(run_id: str, user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    run = _owned_run(db, user, run_id)
    from app.agent.operation_plans import VERSION, plan_info
    plan = plan_info(db, run) if getattr(run, 'graph_version', None) == VERSION else None
    operation = None if plan else db.scalars(select(OperationAudit).where(OperationAudit.run_id == run_id,
        OperationAudit.actor_user_id == user.id)).first()
    return {'id': run.id, 'conversation_id': run.conversation_id, 'status': run.status,
            'error_code': run.error_code, 'started_at': run.started_at, 'finished_at': run.finished_at,
            'operation_plan': plan, 'operation': operation_info(operation) if operation else None}


@router.get('/operation-audits')
def operation_audits(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                     action: str | None = Query(None, max_length=48),
                     status: str | None = Query(None, max_length=24),
                     user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    query = select(OperationAudit).where(OperationAudit.actor_user_id == user.id)
    if action:
        query = query.where(OperationAudit.action_type == action)
    if status:
        query = query.where(OperationAudit.execution_status == status)
    rows = db.scalars(query.order_by(OperationAudit.created_at.desc(), OperationAudit.id.desc())
                      .offset((page - 1) * page_size).limit(page_size)).all()
    return {'items': [operation_info(row) for row in rows], 'page': page, 'page_size': page_size}


@router.get('/operations/{operation_id}')
def get_operation(operation_id: str, user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    operation = db.scalars(select(OperationAudit).where(OperationAudit.operation_id == operation_id,
        OperationAudit.actor_user_id == user.id)).first()
    if operation is None:
        raise HTTPException(status_code=404, detail='操作不存在')
    if any(role.role_code=='admin' for role in user.roles):
        from app.services.platform_operations import refresh_observation
        refresh_observation(db, operation)
    return operation_info(operation)


class OperationDecision(BaseModel):
    model_config = ConfigDict(extra='forbid')
    decision: str


@router.post('/operations/{operation_id}/decision', status_code=202)
async def decide(operation_id: str, body: OperationDecision, request: Request,
                 user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    from app.services.operation_service import decide_operation, OperationConflict, OperationNotFound
    from app.agent.graph import build_graph
    from app.agent.recovery import start_resume
    user_id = user.id
    operation = db.scalars(select(OperationAudit).where(OperationAudit.operation_id == operation_id,
        OperationAudit.actor_user_id == user_id)).first()
    if not operation:
        raise HTTPException(status_code=404, detail='操作不存在')
    from app.schemas.platform_action import ACTIONS
    if getattr(operation, 'action_type', None) in {*ACTIONS, 'image_build'} and not any(role.role_code == 'admin' for role in user.roles):
        raise HTTPException(status_code=403, detail='仅管理员可以审批平台操作')
    run = db.get(AgentRun, operation.run_id) if operation.run_id else None
    if not run or run.graph_version not in ('phase2-v1', 'phase4-v1', 'multi-op-v1'):
        raise HTTPException(status_code=409, detail='审批版本不可恢复')
    plan_id = None
    if run.graph_version == 'multi-op-v1':
        from app.models.agent import AgentOperationPlan as Plan, AgentOperationPlanItem as Item
        plan_id = db.scalar(select(Plan.id).join(Item).where(Plan.user_id == user_id, Plan.run_id == run.id,
            Item.id == operation.plan_item_id, Item.operation_id == operation_id, Item.status == 'awaiting_approval'))
        if not plan_id or operation.approval_status != 'pending':
            raise HTTPException(status_code=409, detail='该项已处理或无法审批')
    checkpoint_run_id = operation.run_id
    approval_status = operation.approval_status
    # End the MySQL read transaction before waiting on PostgreSQL.  The decision
    # service subsequently reloads and locks all authoritative rows.
    db.rollback()
    saver = getattr(request.app.state, 'checkpointer', None)
    if saver is None and approval_status == 'pending':
        raise HTTPException(status_code=503, detail='审批服务暂不可用')
    if body.decision not in ('approved', 'rejected'):
        raise HTTPException(status_code=422, detail='审批决定无效')
    try:
        if approval_status == 'pending':
            graph = build_graph(None, None, max_iterations=1, max_tool_calls=1, checkpointer=saver)
            state = await graph.aget_state({'configurable': {'thread_id': checkpoint_run_id}})
            interrupts = [entry.value for task in state.tasks for entry in task.interrupts]
            if plan_id:
                from app.agent.plan_scheduler import matches_interrupt
                if not matches_interrupt(state, plan_id):
                    raise HTTPException(status_code=409, detail='计划检查点不匹配')
            elif ((state.values or {}).get('operation_id') != operation_id or len(interrupts) != 1 or
                    not isinstance(interrupts[0], dict) or interrupts[0].get('operation_id') != operation_id):
                raise HTTPException(status_code=409, detail='审批状态不可恢复')
        op = decide_operation(db, user_id, operation_id, body.decision)
        run_id = op.run_id
        from app.agent.recovery import stop_approval_wait
        locked_run = db.get(AgentRun, run_id)
        if not locked_run:
            raise OperationConflict('run unavailable')
        if not plan_id:
            stop_approval_wait(locked_run)
        run_status = locked_run.status
        db.commit()
    except OperationNotFound:
        db.rollback()
        raise HTTPException(status_code=404, detail='操作不存在') from None
    except OperationConflict:
        db.rollback()
        raise HTTPException(status_code=409, detail='审批状态已变化或已过期') from None
    except HTTPException:
        raise
    except Exception:
        db.rollback()
        raise HTTPException(status_code=503, detail='审批服务暂不可用') from None
    if run_status == 'resume_pending' and saver is not None:
        start_resume(run_id, saver)
    return {'run_id': run_id, 'operation_id': operation_id, 'status': run_status}


@router.post('/runs/{run_id}/cancel')
def cancel_run(run_id: str, user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    locator = _owned_run(db, user, run_id)
    conversation = _owned(db, user, locator.conversation_id, lock=True) if locator.conversation_id else None
    run = _owned_run(db, user, run_id, lock=True)
    if getattr(run, 'graph_version', None) == 'multi-op-v1':
        if conversation and conversation.active_run_id == run_id and not run.finished_at:
            from app.agent.operation_plans import cancel_plan
            if not cancel_plan(db, run):
                raise HTTPException(status_code=409, detail='计划状态已变化')
    elif run.status in ('preparing_approval', 'awaiting_approval', 'resume_pending'):
        operation = db.scalars(select(OperationAudit).where(OperationAudit.run_id == run_id).with_for_update()).first()
        if operation and operation.intent_committed_at:
            raise HTTPException(status_code=409, detail='操作已受理，无法取消')
        if run.lease_until and run.lease_until > utcnow():
            raise HTTPException(status_code=409, detail='操作正在恢复，请稍后查询状态')
        if conversation and conversation.active_run_id == run_id:
            if operation:
                operation.approval_status = 'cancelled'
                operation.execution_status = 'cancelled'
                operation.finished_at = utcnow()
                db.execute(update(AgentToolExecution).where(AgentToolExecution.operation_id == operation.operation_id)
                           .values(execution_status='cancelled', finished_at=utcnow()))
            from app.agent.recovery import stop_approval_wait
            stop_approval_wait(run)
            run.cancel_requested_at = utcnow()
            run.status = 'cancelled'
            run.finished_at = utcnow()
            conversation.active_run_id = None
            db.commit()
    elif run.status in ('queued', 'running') and run.cancel_requested_at is None:
        run.cancel_requested_at = utcnow()
        db.commit()
    return {'id': run.id, 'status': run.status, 'cancel_requested': run.cancel_requested_at is not None}


class MemoryUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    memory_value: object


def _memory_info(item):
    return {'id': item.id, 'memory_type': item.memory_type, 'memory_key': item.memory_key,
            'memory_value': item.memory_value, 'status': item.status, 'version': item.version,
            'expires_at': item.expires_at, 'created_at': item.created_at, 'updated_at': item.updated_at}


def _owned_memory(db, user, memory_id, lock=False):
    query = select(AgentMemory).where(AgentMemory.id == memory_id, AgentMemory.user_id == user.id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    item = db.scalars(query).first()
    if item is None:
        raise HTTPException(status_code=404, detail='记忆不存在')
    return item


@router.get('/memories')
def list_memories(user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    items = db.scalars(select(AgentMemory).where(AgentMemory.user_id == user.id,
        AgentMemory.status.in_(['active', 'pending'])).order_by(AgentMemory.updated_at.desc()).limit(100)).all()
    return [_memory_info(item) for item in items]


@router.patch('/memories/{memory_id}')
def update_memory(memory_id: int, body: MemoryUpdate, user: User = Depends(authenticated_user),
                  db: Session = Depends(get_db)):
    value = json.dumps(body.memory_value, ensure_ascii=False)
    if len(value) > 4000 or re.search(r'(?i)password|passwd|secret|token|api[_ -]?key|密码|密钥|凭据|\bsk-[a-z0-9_-]+', value):
        raise HTTPException(status_code=422, detail='记忆过长或可能包含敏感信息')
    item = _owned_memory(db, user, memory_id, lock=True)
    item.memory_value = body.memory_value
    item.version += 1
    item.status = 'active'
    db.commit()
    return _memory_info(item)


@router.delete('/memories/{memory_id}', status_code=204)
def delete_memory(memory_id: int, user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    item = _owned_memory(db, user, memory_id, lock=True)
    db.delete(item)
    db.commit()
    return Response(status_code=204)
