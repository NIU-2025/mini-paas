from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field
from app.services.monitoring.promql_catalog import TimeRange
from kubernetes.client.exceptions import ApiException
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.api.auth_dependencies import authenticated_user, require_admin
from app.db.dependencies import get_db
from app.models import User
from app.services import monitoring_service as monitoring

router = APIRouter()


Name = Annotated[str, Path(max_length=253, pattern=r'^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$')]


class NoParams(BaseModel):
    model_config = ConfigDict(extra='forbid')


class HistoryParams(NoParams):
    range: TimeRange = '1h'


class LogParams(NoParams):
    container: str | None = Field(None, max_length=63, pattern=r'^[a-z0-9]([-a-z0-9]*[a-z0-9])?$')
    tail_lines: int = Field(100, ge=1, le=500)


def _query(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except PermissionError:
        raise HTTPException(status_code=403, detail='没有权限访问该监控对象') from None
    except ValueError:
        raise HTTPException(status_code=422, detail='请检查查询范围或容器名称') from None
    except ApiException as error:
        if error.status == 404:
            raise HTTPException(status_code=404, detail='监控对象不存在') from None
        raise HTTPException(status_code=503, detail='Kubernetes API 暂不可用') from None
    except Exception:
        raise HTTPException(status_code=503, detail='Kubernetes API 暂不可用') from None


@router.get('/admin/monitoring/overview')
def monitoring_overview(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    users = db.scalars(select(User).order_by(User.id)).all()
    return _query(monitoring.overview, users)


@router.get('/admin/monitoring/nodes/{node_name}')
def monitoring_node(node_name: Name, admin: User = Depends(require_admin)):
    return _query(monitoring.node_detail, node_name)


@router.get('/admin/monitoring/namespaces/{namespace_name}/pods')
def monitoring_namespace(namespace_name: Name, admin: User = Depends(require_admin)):
    result = _query(monitoring.workspace, None, namespace_name)
    if not result['namespace_exists']:
        raise HTTPException(status_code=404, detail='Namespace 不存在')
    return result


@router.get('/monitoring/workspace')
def monitoring_workspace(user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    return _query(monitoring.workspace, user, db=db)

@router.get('/monitoring/workspace/metrics')
def workspace_metrics(params: Annotated[HistoryParams, Query()], user: User = Depends(authenticated_user),
                      db: Session = Depends(get_db)):
    return _query(monitoring.workspace_history, db, user, params.range)


@router.get('/monitoring/workspace/pods/{pod_name}/metrics')
def pod_metrics(pod_name: Name, params: Annotated[HistoryParams, Query()], user: User = Depends(authenticated_user),
                db: Session = Depends(get_db)):
    return _query(monitoring.workspace_pod, db, user, pod_name, 'metrics', time_range=params.range)


@router.get('/monitoring/workspace/pods/{pod_name}/events')
def pod_events(pod_name: Name, params: Annotated[NoParams, Query()], user: User = Depends(authenticated_user),
               db: Session = Depends(get_db)):
    return _query(monitoring.workspace_pod, db, user, pod_name, 'events')


@router.get('/monitoring/workspace/pods/{pod_name}/logs')
def pod_logs(pod_name: Name, params: Annotated[LogParams, Query()], user: User = Depends(authenticated_user),
             db: Session = Depends(get_db)):
    return _query(monitoring.workspace_pod, db, user, pod_name, 'logs', container=params.container or 'workload',
                  tail_lines=params.tail_lines)


@router.get('/admin/monitoring/cluster/metrics')
def cluster_metrics(params: Annotated[HistoryParams, Query()], admin: User = Depends(require_admin)):
    return _query(monitoring.node_history, params.range)


@router.get('/admin/monitoring/cluster/disks')
def cluster_disks(admin: User = Depends(require_admin)):
    return _query(monitoring.node_disks)


@router.get('/admin/monitoring/nodes/{node_name}/metrics')
def node_metrics(node_name: Name, params: Annotated[HistoryParams, Query()], admin: User = Depends(require_admin)):
    return _query(monitoring.node_history, params.range, node_name)


@router.get('/admin/monitoring/nodes/{node_name}/events')
def node_events(node_name: Name, admin: User = Depends(require_admin)):
    return _query(monitoring.node_events, node_name)


@router.get('/admin/monitoring/components')
def components(admin: User = Depends(require_admin)):
    return _query(monitoring.components_health)


@router.get('/admin/monitoring/components/{pod_name}/logs')
def component_logs(pod_name: Name, params: Annotated[LogParams, Query()], admin: User = Depends(require_admin)):
    return _query(monitoring.admin_pod, 'kube-system', pod_name, 'logs', component=True, **params.model_dump())


@router.get('/admin/monitoring/prometheus/targets')
def targets(admin: User = Depends(require_admin)):
    return _query(monitoring.targets_health)


@router.get('/admin/monitoring/pods/{namespace}/{pod_name}/events')
def admin_pod_events(namespace: Name, pod_name: Name, admin: User = Depends(require_admin)):
    return _query(monitoring.admin_pod, namespace, pod_name, 'events')


@router.get('/admin/monitoring/pods/{namespace}/{pod_name}/logs')
def admin_pod_logs(namespace: Name, pod_name: Name, params: Annotated[LogParams, Query()],
                   admin: User = Depends(require_admin)):
    return _query(monitoring.admin_pod, namespace, pod_name, 'logs', **params.model_dump())
