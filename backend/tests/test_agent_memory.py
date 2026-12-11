import unittest
from app.agent.memory import explicit_memory, select_relevant_memories


class MemoryTests(unittest.TestCase):
    def test_only_explicit_non_sensitive_requests_are_memorized(self):
        self.assertEqual(explicit_memory('记住：我更喜欢中文回答'), '我更喜欢中文回答')
        self.assertIsNone(explicit_memory('我更喜欢中文回答'))
        self.assertIsNone(explicit_memory('记住我的密码是 abc123'))

    def test_irrelevant_and_archived_memories_are_not_selected(self):
        memories = [{'status': 'active', 'memory_value': '喜欢中文回答'},
                    {'status': 'archived', 'memory_value': '中文回复'},
                    {'status': 'active', 'memory_value': '喜欢咖啡'}]
        selected = select_relevant_memories(memories, '请用中文回答', 100)
        self.assertEqual(selected, ['喜欢中文回答'])
