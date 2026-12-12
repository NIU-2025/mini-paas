"""Optional PostgreSQL integration tests; use a dedicated disposable test database.

Set MINI_PAAS_POSTGRES_TESTS=1 and MINI_PAAS_POSTGRES_TEST_DSN to a DSN whose
DB name contains 'test'. Never point this test at a business database.
"""
import os
import unittest
from uuid import uuid4


@unittest.skipUnless(os.getenv('MINI_PAAS_POSTGRES_TESTS') == '1',
                     'set MINI_PAAS_POSTGRES_TESTS=1 for isolated PostgreSQL integration')
class PostgresCheckpointIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_setup_restart_resume_and_thread_isolation(self):
        from psycopg.conninfo import conninfo_to_dict
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
        from langgraph.graph import START, END, StateGraph
        from langgraph.types import Command, interrupt
        from typing import TypedDict

        dsn = os.getenv('MINI_PAAS_POSTGRES_TEST_DSN', '')
        if not dsn:
            self.fail('MINI_PAAS_POSTGRES_TEST_DSN is required')
        try:
            database = conninfo_to_dict(dsn).get('dbname', '')
        except Exception:
            self.fail('invalid isolated test DSN')
        if not database or 'test' not in database.lower() or database.lower() == 'mini_paas_checkpoint':
            self.fail('DSN must explicitly name a dedicated test database containing test')

        class State(TypedDict, total=False):
            value: str
            result: str

        async def pause(state):
            decision = interrupt({'value': state['value']})
            return {'result': decision}

        def compile_graph(saver):
            builder = StateGraph(State)
            builder.add_node('pause', pause)
            builder.add_edge(START, 'pause')
            builder.add_edge('pause', END)
            return builder.compile(checkpointer=saver)

        ids = ['test-' + str(uuid4()), 'test-' + str(uuid4())]
        configs = [{'configurable': {'thread_id': thread}} for thread in ids]
        try:
            async with AsyncPostgresSaver.from_conn_string(dsn) as saver:
                await saver.setup()
                await saver.setup()
                graph = compile_graph(saver)
                for config, value in zip(configs, ('first', 'second')):
                    await graph.ainvoke({'value': value}, config, durability='sync')
                first = await graph.aget_state(configs[0])
                second = await graph.aget_state(configs[1])
                self.assertEqual(first.tasks[0].interrupts[0].value, {'value': 'first'})
                self.assertEqual(second.tasks[0].interrupts[0].value, {'value': 'second'})
            async with AsyncPostgresSaver.from_conn_string(dsn) as saver:
                graph = compile_graph(saver)
                resumed = await graph.ainvoke(Command(resume='approved'), configs[0], durability='sync')
                self.assertEqual(resumed['result'], 'approved')
                second = await graph.aget_state(configs[1])
                self.assertEqual(second.tasks[0].interrupts[0].value, {'value': 'second'})
        finally:
            # The only deleted records are random thread IDs created by this test.
            async with AsyncPostgresSaver.from_conn_string(dsn) as saver:
                for thread in ids:
                    await saver.adelete_thread(thread)
