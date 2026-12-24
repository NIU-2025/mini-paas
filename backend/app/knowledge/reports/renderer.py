import html
import json
import re
from hashlib import sha256
from pathlib import Path
from datetime import datetime, date, timedelta
from time import monotonic

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.core.config import settings as cfg
from app.core.model_transport import checked_sync_client, ModelDestinationError, network_error_message
from app.core.token_budget import BudgetError, prepare_messages
from .periods import TITLES, USER_WEEK, MONTH, zone


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid', str_strip_whitespace=True)


class Finding(Strict):
    text: str = Field(min_length=1, max_length=360)
    fact_ids: list[str] = Field(min_length=1, max_length=8)


class Risk(Strict):
    title: str = Field(min_length=1, max_length=80)
    analysis: str = Field(min_length=1, max_length=360)
    fact_ids: list[str] = Field(min_length=1, max_length=8)


class Analysis(Strict):
    summary: str = Field(min_length=1, max_length=600)
    highlights: list[Finding] = Field(max_length=8)
    risks: list[Risk] = Field(max_length=8)
    recommendations: list[Finding] = Field(max_length=8)


def validate(raw, facts, personal):
    result = Analysis.model_validate_json(raw)
    texts = [result.summary]
    for entry in result.highlights + result.risks + result.recommendations:
        if not set(entry.fact_ids) <= facts.keys():
            raise ValueError('unknown fact')
        texts.extend([entry.text] if isinstance(entry, Finding) else [entry.title, entry.analysis])
    for text in texts:
        if re.search(r'\d|https?://|token|password|secret|bearer|api[_ -]?key|授权码|密码|密钥|[\n<>]', text, re.I):
            raise ValueError('unsafe analysis')
        if personal and re.search(r'节点|集群|镜像构建|其他用户|管理员|平台整体|cluster|build\.|node', text, re.I):
            raise ValueError('out of scope')
    return result.model_dump()


def analyse(data):
    started = monotonic()
    metadata = dict(status='degraded', reason='未配置报告 Prompt 或模型', model=cfg.llm_model, usage=None,
                    generated_at=datetime.now(zone()).isoformat(), template_version=1)
    try:
        prompt = Path(__file__).with_name('report_generation.md').read_text(encoding='utf-8-sig')
        if not prompt.strip() or not cfg.llm_model or not cfg.llm_api_key or not cfg.llm_base_url:
            return metadata
        metadata['prompt_version'] = sha256(prompt.encode()).hexdigest()
        facts = dict(data['facts'])
        body = {k: data[k] for k in ('report_type','period','quality')}
        body['facts'] = facts
        content = json.dumps(body, ensure_ascii=False)
        if len(content.encode()) > 32000:  # Independent HTTP payload hard limit, in UTF-8 bytes.
            raise BudgetError('REPORT_BYTES_EXCEEDED', '报告材料超过传输字节上限，分析暂不可用')
        messages = [{'role':'system','content':prompt}, {'role':'user','content':content}]
        prepare_messages(messages, {'response_format': {'type':'json_object'}}, scene='report_analysis')
        with checked_sync_client(cfg.llm_base_url, timeout=60) as client:
            response = client.post(cfg.llm_base_url.rstrip('/')+'/chat/completions',
                headers={'Authorization': 'Bearer '+cfg.llm_api_key}, json={
                    'model': cfg.llm_model, 'messages': messages,
                    'max_tokens': cfg.knowledge_report_max_output_tokens, 'response_format': {'type':'json_object'}})
        response.raise_for_status()
        payload = response.json()
        metadata['usage'] = {k:v for k,v in (payload.get('usage') or {}).items()
                             if k in ('prompt_tokens','completion_tokens','total_tokens') and type(v) is int} or None
        metadata['analysis'] = validate(payload['choices'][0]['message']['content'], facts, data['report_type']==USER_WEEK)
        metadata.update(status='available', reason=None)
    except httpx.HTTPStatusError as error:
        try:
            payload = error.response.json()
            detail = payload.get('error') or {}
            code = detail.get('code') if isinstance(detail, dict) else None
        except Exception:
            code = None
        metadata['reason'] = '模型上下文超限，请联系管理员调低内部预算' if code == 'context_length_exceeded' else '模型服务暂不可用'
    except BudgetError as error:
        metadata['reason'] = error.public_message
    except (ModelDestinationError, httpx.TransportError) as error:
        metadata['reason'] = network_error_message(error)
    except (OSError, UnicodeError):
        metadata['reason'] = '缺少可用的报告 Prompt'
    except Exception:
        metadata['reason'] = '模型服务或分析结果校验失败'
    finally:
        metadata['duration_ms'] = int((monotonic()-started)*1000)
    return metadata


def safe(value):
    return re.sub(r'([\\*_\[\]()|#~!])', r'\\\1', html.escape(str(value).replace('\n',' ')))


def title(data):
    start, end = data['period']
    return f"{TITLES[data['report_type']]}（{start} 至 {date.fromisoformat(end)-timedelta(days=1)}）"


def markdown(data):
    info, quality = data['generation'], data['quality']
    analysis = info.get('analysis') or {}
    rows = ['# '+title(data), '', f"> 统计周期 [{', '.join(data['period'])}) · {zone()} · 生成时间 {info['generated_at']}",
            f"> 有效日快照 {quality['covered']}/{quality['days']} · {quality['status']}", '', '## 1. 运行概览',
            safe(analysis.get('summary', '仅统计数据，分析暂不可用。'+str(info['reason'])))]
    def findings(key):
        for item in analysis.get(key, []):
            text = item['text'] if key != 'risks' else item['title']+' · '+item['analysis']
            rows.append('- '+safe(text)+' （'+', '.join(safe(x) for x in item['fact_ids'])+'）')
    findings('highlights')
    for resources, heading in [(True,'## 2. 资源使用情况'),(False,'## 3. 实例与业务运行')]:
        rows.extend(['', heading, '', '| 指标 ID | 数值 | 单位 | 覆盖 | 来源 |','|---|---:|---|---|---|'])
        for key, fact in data['facts'].items():
            if key.startswith(('cluster.', 'workspace.')) != resources:
                continue
            coverage = fact.get('coverage')
            shown = f'{coverage:.1%}' if coverage is not None else '—'
            rows.append(f"|{safe(key)}|{fact['value']}|{safe(fact['unit'])}|{shown}|{safe(fact['source'])}|")
    for key, item in data['instances'].items():
        rows.append(f"\n- 实例 {key} · {safe(item['name'])} · "+safe(item['operations'] or '未记录终态操作'))
    if data['report_type']==MONTH:
        rows.extend(['','### 日均趋势（%）','','| 日期 | CPU | 内存 | 根分区 |','|---|---|---|---|'])
        for item in data['trend']:
            rows.append('|'+ '|'.join(str(item.get(k,'—')) for k in ('day','cpu','memory','disk'))+'|')
    rows.extend(['','## 4. 异常与风险'])
    findings('risks')
    if not analysis.get('risks'):
        rows.append('没有足够依据列出风险，不能据此判断全期无异常。')
    rows.extend(['','## 5. 运维建议'])
    findings('recommendations')
    if not analysis.get('recommendations'):
        rows.append('暂无有证据支持的建议。')
    rows.extend(['','## 6. 数据来源与限制','采集时点值不代表全日平均。缺失采样不计为零。操作按完成时间统计，事件并非完整归档。',
                 '资源按有效采样时长加权，峰值取最高样本。停止实例仍可能占用预留资源。'])
    rows.append('个人使用量仅包含已验证归属的工作负载，配额为采集时点值。' if data['report_type']==USER_WEEK else
                'CPU 按逻辑核平均，内存及根分区按总容量加权。预留比例与实际使用率分母不同，不能直接相减。活跃账号指提交操作的用户。')
    if quality['missing_metrics']:
        rows.append('采样不完整的指标包括 '+safe(', '.join(quality['missing_metrics'])))
    return '\n'.join(rows) + '\n'
