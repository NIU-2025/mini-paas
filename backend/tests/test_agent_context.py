import unittest
from types import SimpleNamespace
from app.agent.context import clip_history, partition_history, summary_batch


class ContextTests(unittest.TestCase):
    def test_only_unsummarized_old_complete_turns_are_selected(self):
        rows = [SimpleNamespace(sequence_no=i + 1, role=role, content=str(i))
                for i, role in enumerate(['user', 'assistant', 'user', 'assistant', 'user', 'assistant', 'user'])]
        old, recent = partition_history(rows, summary_until=2, recent_turns=1)
        self.assertEqual([row.sequence_no for row in old], [3, 4])
        self.assertEqual([row.sequence_no for row in recent], [5, 6, 7])

    def test_summary_never_advances_past_unincluded_turn(self):
        rows = [SimpleNamespace(sequence_no=1, role='user', content='small'),
                SimpleNamespace(sequence_no=2, role='assistant', content='ok'),
                SimpleNamespace(sequence_no=3, role='user', content='X' * 500),
                SimpleNamespace(sequence_no=4, role='assistant', content='large')]
        batch = summary_batch(rows, byte_budget=100)
        self.assertEqual([item.sequence_no for item in batch], [1, 2])

    def test_context_budget_keeps_latest_user_message(self):
        history = [('user', 'old' * 100), ('assistant', 'answer' * 100), ('user', 'latest')]
        self.assertEqual(clip_history(history, 40), [('user', 'latest')])
