import hmac
import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone
from sqlalchemy import func, select, text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session
from app.core.config import settings
from app.core.security import hash_code
from app.models import EmailVerificationCode, User
from app.services.email_service import send_verification_email

logger = logging.getLogger('uvicorn.error')


def verify_record(record: EmailVerificationCode, email: str, purpose: str, code: str, now: datetime) -> bool:
    """Validate a locked record; caller must persist both failed attempts and consumption."""
    if (record.email != email or record.purpose != purpose or record.consumed_at is not None
            or record.expires_at <= now or record.attempts >= settings.email_code_max_attempts):
        return False
    if not hmac.compare_digest(record.code_hash, hash_code(email, purpose, code)):
        record.attempts += 1
        return False
    record.consumed_at = now
    return True


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def send_code(db, email: str, purpose: str, request_ip: str | None) -> None:
    """Serialize per-email and per-IP limits across workers using MySQL advisory locks."""
    now = utcnow()
    names = ['mp:' + hashlib.sha256(('email:' + email).encode()).hexdigest()[:48]]
    if request_ip:
        names.append('mp:' + hashlib.sha256(('ip:' + request_ip).encode()).hexdigest()[:48])
    bind = db.get_bind()
    engine = bind.engine if isinstance(bind, Connection) else bind
    with engine.connect() as lock_conn:
        # Keep lock and queries on one checked-out connection to avoid pool starvation.
        with Session(bind=lock_conn) as code_db:
            return _send_code_locked(lock_conn, code_db, names, email, purpose, request_ip, now)


def _send_code_locked(lock_conn, db, names, email, purpose, request_ip, now):
        acquired = []
        try:
            for name in sorted(names):
                if lock_conn.execute(text('SELECT GET_LOCK(:name, 3)'), {'name': name}).scalar() != 1:
                    return
                acquired.append(name)
            recent = now - timedelta(hours=1)
            count = db.scalar(select(func.count()).select_from(EmailVerificationCode).where(
                EmailVerificationCode.email == email, EmailVerificationCode.created_at >= recent))
            latest = db.scalar(select(func.max(EmailVerificationCode.created_at)).where(
                EmailVerificationCode.email == email, EmailVerificationCode.purpose == purpose))
            ip_count = (db.scalar(select(func.count()).select_from(EmailVerificationCode).where(
                EmailVerificationCode.request_ip == request_ip, EmailVerificationCode.created_at >= recent))
                if request_ip else 0)
            if (count >= settings.email_code_max_sends_per_hour or ip_count >= 20
                    or (latest and latest > now - timedelta(seconds=settings.email_code_resend_interval_seconds))):
                return
            exists = db.scalar(select(User.id).where(User.email == email)) is not None
            eligible = (purpose == 'register' and not exists) or (purpose == 'reset_password' and exists)
            code = f'{secrets.randbelow(1_000_000):06d}'
            # A dummy record for ineligible addresses keeps the public response and IP limits consistent.
            db.add(EmailVerificationCode(email=email, purpose=purpose, code_hash=hash_code(email, purpose, code),
                    expires_at=now + timedelta(minutes=settings.email_code_expire_minutes),
                    consumed_at=None if eligible else now, attempts=0, request_ip=request_ip, created_at=now))
            db.commit()
            # GET_LOCK started the externally owned connection transaction.
            lock_conn.commit()
            if eligible:
                try:
                    send_verification_email(email, code)
                except Exception as error:
                    logger.warning('SMTP delivery failed: %s', type(error).__name__)
        finally:
            for name in reversed(acquired):
                lock_conn.execute(text('SELECT RELEASE_LOCK(:name)'), {'name': name})


def latest_code_for_update(db, email: str, purpose: str):
    # Row lock makes concurrent verification and consumption mutually exclusive.
    return db.scalars(select(EmailVerificationCode).where(
        EmailVerificationCode.email == email, EmailVerificationCode.purpose == purpose)
        .order_by(EmailVerificationCode.created_at.desc(), EmailVerificationCode.id.desc())
        .limit(1).with_for_update()).first()
