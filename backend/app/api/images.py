from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.api.auth_dependencies import authenticated_user, require_admin
from app.db.dependencies import get_db
from app.models import ContainerImage, User
from app.schemas.image import ImageCreate, ImageUpdate

router = APIRouter()


def image_info(image, admin=False):
    result = {'id': image.id, 'display_name': image.display_name, 'image_ref': image.image_ref,
              'description': image.description}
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
    if any(key in changes and changes[key] is None for key in ('display_name', 'image_ref', 'image_pull_policy', 'is_active')):
        raise HTTPException(status_code=422, detail='必填字段不能为空')
    for key, value in changes.items():
        setattr(image, key, value)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail='镜像地址已存在') from None
    db.refresh(image)
    return image_info(image, True)
