from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.core.config import settings

PLATFORM_WEEK = 'platform_weekly_report'
USER_WEEK = 'user_weekly_report'
MONTH = 'platform_monthly_report'
TITLES = {PLATFORM_WEEK: '平台运行周报', USER_WEEK: '用户运行周报', MONTH: '平台运行月报'}


def zone():
    return ZoneInfo(settings.knowledge_report_timezone)


def today():
    return datetime.now(zone()).date()


def utc(day):
    return datetime.combine(day, datetime.min.time(), zone()).astimezone(timezone.utc).replace(tzinfo=None)


def local(value):
    return value.replace(tzinfo=timezone.utc).astimezone(zone()).date() if value else None


def relative(period, now=None):
    now = now or today()
    if period == 'last_month':
        end = now.replace(day=1)
        return (end - timedelta(days=1)).replace(day=1), end
    end = now - timedelta(days=now.weekday())
    return end - timedelta(days=7), end


def end_date(kind, start):
    if kind == MONTH:
        if start.day != 1:
            raise ValueError('月报从每月第一天开始')
        return (start + timedelta(days=32)).replace(day=1)
    if kind == 'snapshot':
        return start + timedelta(days=1)
    if kind not in TITLES or start.weekday():
        raise ValueError('周报从周一开始')
    return start + timedelta(days=7)
