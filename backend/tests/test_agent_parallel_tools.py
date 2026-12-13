import asyncio
import unittest
from app.agent.graph import parallel_reads, RunCancelled


class ParallelReads(unittest.IsolatedAsyncioTestCase):
    async def test_concurrency_order_and_timeout(self):
        active = peak = 0

        async def dispatch(call):
            nonlocal active, peak
            active += 1
            peak = max(active, peak)
            await asyncio.sleep((6 - call['id']) / 1000)
            active -= 1
            if call['id'] == 2:
                raise TimeoutError()
            return call['id']

        result = await parallel_reads([{'name': 'read', 'id': i} for i in range(6)], dispatch, 3)
        self.assertEqual(peak, 3)
        self.assertEqual(result[2]['error']['code'], 'TOOL_TIMEOUT')
        self.assertEqual(result[:2] + result[3:], [0, 1, 3, 4, 5])

    async def test_cancellation_is_not_tool_failure(self):
        async def cancel(call):
            raise RunCancelled()
        with self.assertRaises(RunCancelled):
            await parallel_reads([{'name': 'read'}], cancel, 1)
