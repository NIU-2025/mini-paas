from fastapi import APIRouter, Depends, HTTPException
from kubernetes.client.exceptions import ApiException
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.api.auth_dependencies import authenticated_user, require_admin
from app.db.dependencies import get_db
from app.models import User
from app.services import monitoring_service as monitoring

router = APIRouter()


def _query(function, *args):
    try:
        return function(*args)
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
def monitoring_node(node_name: str, admin: User = Depends(require_admin)):
    return _query(monitoring.node_detail, node_name)


@router.get('/admin/monitoring/namespaces/{namespace_name}/pods')
def monitoring_namespace(namespace_name: str, admin: User = Depends(require_admin)):
    result = _query(monitoring.workspace, None, namespace_name)
    if not result['namespace_exists']:
        raise HTTPException(status_code=404, detail='Namespace 不存在')
    return result


@router.get('/monitoring/workspace')
def monitoring_workspace(user: User = Depends(authenticated_user)):
    return _query(monitoring.workspace, user)
