import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr
from app.core.config import settings


def send_verification_email(email: str, code: str) -> None:
    if settings.smtp_use_ssl and settings.smtp_use_starttls:
        raise ValueError('SMTP SSL 和 STARTTLS 不能同时启用')
    if not settings.smtp_use_ssl and not settings.smtp_use_starttls:
        raise ValueError('SMTP 必须启用 SSL 或 STARTTLS')
    if not settings.smtp_host or not settings.smtp_from_email:
        raise ValueError('SMTP 未配置')
    message = EmailMessage()
    message['Subject'] = 'Mini-PaaS 邮箱验证码'
    message['From'] = formataddr((settings.smtp_from_name, settings.smtp_from_email))
    message['To'] = email
    message.set_content(f'您的验证码是 {code}，{settings.email_code_expire_minutes} 分钟内有效。请勿将验证码告诉他人。')
    context = ssl.create_default_context()
    if settings.smtp_use_ssl:
        connection = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=settings.smtp_timeout_seconds, context=context)
    else:
        connection = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=settings.smtp_timeout_seconds)
    with connection as smtp:
        if settings.smtp_use_starttls:
            smtp.starttls(context=context)
        if settings.smtp_username:
            smtp.login(settings.smtp_username, settings.smtp_password)
        smtp.send_message(message)
