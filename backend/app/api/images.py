import re
import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.api.auth_dependencies import authenticated_user, require_admin
from app.db.dependencies import get_db
from app.models import ContainerImage, User
from app.schemas.image import ImageCreate, ImageUpdate
from app.core.config import settings
from app.services.registry_service import list_registry_images, RegistryError

router = APIRouter()


def image_info(image, admin=False):
    result = {'id': image.id, 'display_name': image.display_name, 'image_ref': image.image_ref,
              'description': image.description, 'ssh_supported': bool(image.ssh_supported)}
    if admin:
        result.update(image_pull_policy=image.image_pull_policy, startup_command=image.startup_command,
                      startup_args=image.startup_args, is_active=image.is_active,
                      created_at=image.created_at, updated_at=image.updated_at)
    return result


@router.get('/images')
def available_images(user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    return [image_info(image) for image in db.scalars(select(ContainerImage).where(ContainerImage.is_active.is_(True)).order_by(ContainerImage.id)).all()]


@router.get('/admin/images')
def admin_images(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    return [image_info(image, True) for image in db.scalars(select(ContainerImage).order_by(ContainerImage.id)).all()]


@router.post('/admin/images', status_code=status.HTTP_201_CREATED)
def create_image(body: ImageCreate, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    if body.ssh_supported and (body.startup_command or body.startup_args):
        raise HTTPException(status_code=422, detail='SSH 镜像不能覆盖启动命令')
    image = ContainerImage(**body.model_dump())
    db.add(image)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail='镜像地址已存在') from None
    db.refresh(image)
    return image_info(image, True)


@router.patch('/admin/images/{image_id}')
def update_image(image_id: int, body: ImageUpdate, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    image = db.get(ContainerImage, image_id, with_for_update=True)
    if image is None:
        raise HTTPException(status_code=404, detail='镜像不存在')
    changes = body.model_dump(exclude_unset=True)
    if any(key in changes and changes[key] is None for key in ('display_name', 'image_ref', 'image_pull_policy', 'is_active', 'ssh_supported')):
        raise HTTPException(status_code=422, detail='必填字段不能为空')
    if changes.get('ssh_supported', image.ssh_supported) and (changes.get('startup_command', image.startup_command) or changes.get('startup_args', image.startup_args)):
        raise HTTPException(status_code=422, detail='SSH 镜像不能覆盖启动命令')
    for key, value in changes.items():
        setattr(image, key, value)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail='镜像地址已存在') from None
    db.refresh(image)
    return image_info(image, True)


class RegistryImport(BaseModel):
    model_config = ConfigDict(extra='forbid')
    items: list[dict] = Field(max_length=100)


@router.get('/admin/registry/images')
def registry_images(admin: User = Depends(require_admin)):
    try:
        with httpx.Client(timeout=settings.registry_http_timeout_seconds, follow_redirects=False) as client:
            return list_registry_images(client, settings.registry_api_url, settings.registry_image_prefix, settings.registry_repository_prefix)
    except RegistryError:
        raise HTTPException(status_code=503, detail='镜像仓库暂不可用') from None


@router.post('/admin/registry/images/import')
def import_registry_images(body: RegistryImport, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    results = []
    for item in body.items:
        repo, tag = item.get('repository'), item.get('tag')
        if (not isinstance(repo, str) or not repo.startswith(settings.registry_repository_prefix)
                or not re.fullmatch(r'[a-z0-9]+(?:[._-][a-z0-9]+)*(?:/[a-z0-9]+(?:[._-][a-z0-9]+)*)+', repo)
                or not isinstance(tag, str) or not re.fullmatch(r'[\w][\w.-]{0,127}', tag, re.ASCII)):
            results.append({'status': 'invalid'})
            continue
        ref = f'{settings.registry_image_prefix}/{repo}:{tag}'
        try:
            values = {key: value for key, value in item.items() if key not in ('repository', 'tag')}
            image_data = ImageCreate(image_ref=ref, **values)
        except (ValidationError, TypeError):
            results.append({'image_ref': ref, 'status': 'invalid'})
            continue
        try:
            if db.scalar(select(ContainerImage.id).where(ContainerImage.image_ref == ref)) is not None:
                results.append({'image_ref': ref, 'status': 'exists'})
                db.rollback()
                continue
            db.add(ContainerImage(**image_data.model_dump()))
            db.commit()
            results.append({'image_ref': ref, 'status': 'imported'})
        except IntegrityError:
            db.rollback()
            results.append({'image_ref': ref, 'status': 'exists'})
    return {'results': results}
