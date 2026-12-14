from datetime import date
import json
import unittest
from unittest.mock import patch
from sqlalchemy import select

from test_knowledge import Documents as Fixture
from app.models.knowledge import ReportRun, KnowledgeVersion, KnowledgeDocument
from app.knowledge.reports import periods, renderer, worker, service
from app.knowledge.reports.aggregation import aggregate
from app.knowledge.search_schema import Metrics


class ReportTests(unittest.TestCase):
    setUp = Fixture.setUp
    run_one = Fixture.run_one

    def test_periods(self):
        self.assertEqual(periods.relative('last_month', date(2024,3,1)), (date(2024,2,1), date(2024,3,1)))
        self.assertEqual(periods.relative('last_week', date(2024,1,1))[0], date(2023,12,25))
        self.assertEqual(periods.utc(date(2024,1,1)).hour, 16)
        self.assertEqual(periods.end_date(periods.MONTH,date(2024,2,1)), date(2024,3,1))

    def test_sampling_missing_and_exclusive_end(self):
        from app.knowledge.reports.collectors import samples, prom
        from datetime import timezone
        start, end = periods.utc(date(2024,2,29)), periods.utc(date(2024,3,1))
        t = int(start.replace(tzinfo=timezone.utc).timestamp())
        with patch.object(prom,'_range',return_value=({t:2,t+300:None,t+86400:999},False)):
            result = samples('cpu','m','fixed',1,start,end)
        self.assertEqual((result['count'],result['sum'],result['max']),(1,2,2))
        self.assertEqual(result['status'],'partial')
        with patch.object(prom,'_range',side_effect=TimeoutError):
            self.assertIsNone(samples('cpu','m','fixed',1,start,end)['sum'])

    def test_weights_and_analysis(self):
        self.assertIsNone(aggregate([], 7))
        values = [dict(step=s, sum=v, max=v, count=1, status='partial', unit='m') for s,v in [(300,3),(600,9)]]
        self.assertEqual(aggregate(values, 2)['avg'], 7)
        data = dict(summary='数据覆盖不足', highlights=[dict(text='样本缺失',fact_ids=['unknown'])],
                    risks=[], recommendations=[])
        with self.assertRaises(ValueError):
            renderer.validate(json.dumps(data),{},False)
        data['highlights'] = []
        data['summary'] = '集群状态'
        with self.assertRaises(ValueError):
            renderer.validate(json.dumps(data),{},True)

    def test_generation_and_current_metrics(self):
        self.enterContext(patch.object(worker,'SessionLocal',self.sessions))
        start = date(2024,1,1)
        with self.sessions.begin() as db:
            for expected in (1,0):
                self.assertEqual(service.enqueue(db, periods.MONTH, start)['created'],expected)
            run = db.get(ReportRun, 1)
            run.report_type=periods.USER_WEEK
            run.scope_type='user'
            run.scope_id=1
            run.period_end=periods.utc(date(2024,1,8))
        task = worker.claim()
        from app.models.agent import OperationAudit
        OperationAudit.__table__.create(self.sessions.kw['bind'])
        with patch.object(worker.aggregation,'activity',return_value={'audit.failed':(1,'次','审计')}), patch.object(renderer.cfg,'llm_api_key',''):
            worker.process(task)
        with self.sessions() as db:
            run = db.get(ReportRun,1)
            self.assertEqual(run.status,'ingesting')
            self.assertIsNone(db.get(KnowledgeDocument, 1).created_by)
            self.assertEqual(db.get(KnowledgeVersion,1).report_data['generation']['status'],'degraded')
        self.assertEqual(self.api.post('documents/1/versions', files={'file':('a.txt', b'fake', 'text/plain')}).status_code,403)
        self.assertEqual(self.api.delete('documents/1').status_code,403)
        self.assertEqual(self.run_one()['status'],'succeeded')
        with self.sessions.begin() as db:
            db.get(ReportRun,1).next_attempt_at=periods.utc(start)
        worker.claim()
        with self.sessions() as db:
            self.assertEqual(db.get(ReportRun,1).status,'succeeded')
            args=Metrics(report_type=periods.USER_WEEK,period_start=start,period_end=date(2024,1,8))
            from app.models import User
            from types import SimpleNamespace
            result=service.metrics_for(db,SimpleNamespace(id=1, roles=[]),args)
            self.assertEqual(result['hits'][0]['version_id'],1)


del Fixture
