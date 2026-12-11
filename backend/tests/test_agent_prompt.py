import unittest
from app.agent.prompts.manager import load_prompt


class PromptTests(unittest.TestCase):
    def test_prompt_is_versioned_and_marks_external_content_untrusted(self):
        prompt, version = load_prompt()
        self.assertTrue(version)
        self.assertIn('不可信', prompt)
        self.assertIn('只读', prompt)
