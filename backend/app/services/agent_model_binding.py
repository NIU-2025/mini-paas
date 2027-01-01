"""Owner-scoped immutable model references for an agent run.

Callers creating a run must commit this binding and the run together. This
module intentionally does not select a system model when a binding is absent.
"""
from sqlalchemy import select
from app.models import User
from app.models.agent import AgentRun
from app.models.model_service import AgentModelBinding
from app.services.personal_model_config import ModelConfigError, current, resolve_version


def bind_run(db, user_id, run_id):
    # The same user row serializes configuration changes and binding selection.
    user = db.scalar(select(User).where(User.id == user_id).with_for_update().execution_options(populate_existing=True))
    if user is None or user.status != 'active':
        raise ModelConfigError('用户不可用')
    run = db.scalar(select(AgentRun).where(AgentRun.id == run_id, AgentRun.user_id == user_id))
    if run is None or db.get(AgentModelBinding, run_id) is not None:
        raise ModelConfigError('任务不存在或已绑定模型')
    llm = current(db, user_id, 'llm')
    if llm is None:
        raise ModelConfigError('请先配置个人大语言模型')
    resolve_version(db, user_id, 'llm', llm.id)
    reranker = current(db, user_id, 'reranker')
    reranker_id = None
    if reranker and reranker.enabled and reranker.credential_ciphertext:
        reranker_id = reranker.id
    binding = AgentModelBinding(run_id=run_id, user_id=user_id, llm_version_id=llm.id,
                                reranker_version_id=reranker_id)
    db.add(binding)
    db.flush()
    return binding


def resolve_run_model(db, user_id, run_id, kind, *, optional=False):
    if kind not in ('llm', 'reranker'):
        raise ModelConfigError('模型类型无效')
    binding = db.scalar(select(AgentModelBinding).join(AgentRun, AgentRun.id == AgentModelBinding.run_id).where(
        AgentModelBinding.run_id == run_id, AgentModelBinding.user_id == user_id, AgentRun.user_id == user_id)
        .execution_options(populate_existing=True))
    version_id = getattr(binding, f'{kind}_version_id', None)
    if optional and kind == 'reranker' and binding is not None and version_id is None:
        return None
    if not version_id:
        raise ModelConfigError('任务未绑定可用的个人模型配置')
    return resolve_version(db, user_id, kind, version_id)
