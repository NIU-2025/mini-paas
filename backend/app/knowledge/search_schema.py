from datetime import date
from typing import Literal, Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator, field_validator
from .reports.periods import relative, end_date

ReportType = Literal['user_weekly_report', 'platform_weekly_report', 'platform_monthly_report']
Identifier = Annotated[int, Field(strict=True, gt=0, le=2**63-1)]


class Period(BaseModel):
    model_config = ConfigDict(extra='forbid')
    period: Literal['last_week', 'last_month'] | None = None
    period_start: date | None = None
    period_end: date | None = None

    @field_validator('period_start', 'period_end', mode='before')
    @classmethod
    def iso_date(cls, v):
        if v is not None and not isinstance(v, date) and (not isinstance(v, str) or date.fromisoformat(v).isoformat() != v):
            raise ValueError('请使用 YYYY-MM-DD')
        return v

    @model_validator(mode='after')
    def check(self):
        if self.period and (self.period_start or self.period_end):
            raise ValueError('请选择一种周期')
        if self.period_start and self.period_end and self.period_start >= self.period_end:
            raise ValueError('结束日期必须晚于开始日期')
        return self

    def bounds(self):
        return relative(self.period) if self.period else (self.period_start, self.period_end)


class Search(Period):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    document_type: Literal['manual', 'technical_document'] | ReportType | None = None
    source_type: Literal['report', 'upload'] | None = None
    doc_id: Identifier | None = None


class AdminSearch(Search):
    target_user_id: Identifier | None = None
    scope: Literal['user', 'platform', 'all'] = 'all'

    @model_validator(mode='after')
    def consistent(self):
        if self.target_user_id and self.scope == 'platform':
            raise ValueError('平台查询不能指定用户')
        return self


class Metrics(Period):
    report_type: Literal['user_weekly_report']
    instance_id: Identifier | None = None
    instance_name: str | None = Field(None, min_length=1, max_length=128)

    @model_validator(mode='after')
    def exact(self):
        start, end = self.bounds()
        if not start or not end or end_date(self.report_type, start) != end:
            raise ValueError('请提供完整自然周期')
        return self


class AdminMetrics(Metrics):
    report_type: ReportType
    target_user_id: Identifier | None = None

    @model_validator(mode='after')
    def platform(self):
        if self.report_type != 'user_weekly_report' and (self.target_user_id or self.instance_id or self.instance_name):
            raise ValueError('平台报告不支持个人筛选')
        return self
