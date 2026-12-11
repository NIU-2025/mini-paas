from uuid import UUID, uuid4
import asyncio
import json
import re
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.api.auth_dependencies import authenticated_user
from app.db.dependencies import get_db
from app.db.session import SessionLocal
from app.models import User
from app.models.agent import AgentConversation, AgentMemory, AgentMessage, AgentRun
from app.agent.runs import begin_run, ConversationNotFound, RunConflict, utcnow
from app.core.config import settings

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
        query = query.with_for_update()
    conversation = db.scalars(query).first()
    if conversation is None:
        raise HTTPException(status_code=404, detail='对话不存在')
    return conversation


def _conversation_info(conversation):
    return {'id': conversation.id, 'title': conversation.title, 'status': conversation.status,
            'last_message_at': conversation.last_message_at, 'created_at': conversation.created_at,
            'updated_at': conversation.updated_at, 'active_run_id': conversation.active_run_id}


@router.post('/conversations', status_code=201)
def create_conversation(body: ConversationCreate, user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    title = body.title.strip()
    if not title:
        raise HTTPException(status_code=422, detail='标题不能为空')
    item = AgentConversation(id=str(uuid4()), user_id=user.id, title=title, status='active')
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
    if body.status is not None:
        if body.status not in ('active', 'archived'):
            raise HTTPException(status_code=422, detail='对话状态无效')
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
    return [{'id': item.id, 'sequence_no': item.sequence_no, 'role': item.role, 'message_type': item.message_type,
             'content': item.content, 'message_status': item.message_status, 'created_at': item.created_at}
            for item in reversed(messages)]


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: UUID
    message: str = Field(min_length=1, max_length=16000)


def _conversation_owned(user_id, conversation_id):
    with SessionLocal() as db:
        return db.scalars(select(AgentConversation.id).where(AgentConversation.id == conversation_id,
                          AgentConversation.user_id == user_id)).first() is not None


def _prepare_run(user_id, conversation_id, request_id, message, version):
    with SessionLocal() as db:
        try:
            run, created = begin_run(db, user_id, conversation_id, request_id, message, settings.llm_model, version)
            return run.id, run.status, created
        except Exception:
            db.rollback()
            raise


@router.post('/conversations/{conversation_id}/chat')
async def chat(conversation_id: str, body: ChatRequest, user: User = Depends(authenticated_user)):
    user_id = user.id
    if not await run_in_threadpool(_conversation_owned, user_id, conversation_id):
        raise HTTPException(status_code=404, detail='对话不存在')
    if not settings.llm_api_key or not settings.llm_model:
        raise HTTPException(status_code=503, detail='助手模型尚未配置')
    message = body.message.strip()
    if not message:
        raise HTTPException(status_code=422, detail='消息不能为空')
    if len(message.encode('utf-8')) > max(1, settings.agent_context_token_budget):
        raise HTTPException(status_code=422, detail='消息过长')
    from app.agent.prompts.manager import load_prompt
    from app.agent.chat import event_stream, start_chat
    _, version = load_prompt()
    try:
        run_id, run_status, created = await run_in_threadpool(_prepare_run, user_id, conversation_id,
                                                              str(body.request_id), message, version)
    except ConversationNotFound:
        raise HTTPException(status_code=404, detail='对话不存在') from None
    except RunConflict:
        raise HTTPException(status_code=409, detail='对话正在执行或请求冲突') from None
    if not created:
        return JSONResponse({'run_id': run_id, 'status': run_status}, status_code=200)
    queue = asyncio.Queue()
    start_chat(user_id, conversation_id, run_id, queue)
    return StreamingResponse(event_stream(queue), media_type='text/event-stream', headers={
        'Cache-Control': 'no-cache, no-transform', 'X-Accel-Buffering': 'no', 'Connection': 'keep-alive'})


def _owned_run(db, user, run_id, lock=False):
    query = select(AgentRun).where(AgentRun.id == run_id, AgentRun.user_id == user.id)
    if lock:
        query = query.with_for_update()
    run = db.scalars(query).first()
    if run is None:
        raise HTTPException(status_code=404, detail='任务不存在')
    return run


@router.get('/runs/{run_id}')
def get_run(run_id: str, user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    run = _owned_run(db, user, run_id)
    return {'id': run.id, 'conversation_id': run.conversation_id, 'status': run.status,
            'error_code': run.error_code, 'started_at': run.started_at, 'finished_at': run.finished_at}


@router.post('/runs/{run_id}/cancel')
def cancel_run(run_id: str, user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    run = _owned_run(db, user, run_id, lock=True)
    if run.status in ('queued', 'running') and run.cancel_requested_at is None:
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
        query = query.with_for_update()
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
