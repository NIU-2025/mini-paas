import unittest
from app.core.config import Settings

# 
class AgentConfigTests(unittest.TestCase):
    def test_agent_limits_are_configurable(self):
        config = Settings(db_password='unused', agent_max_tool_calls=3, agent_run_timeout_seconds=45,
                          llm_model='example-model', _env_file=None)
        self.assertEqual(config.agent_max_tool_calls, 3)
        self.assertEqual(config.agent_run_timeout_seconds, 45)
        self.assertEqual(config.llm_model, 'example-model')
