from dataclasses import dataclass
from typing import Callable
from pydantic import BaseModel


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_schema: type[BaseModel]
    handler: Callable
    allowed_roles: frozenset[str]
    resource_scope: str = 'own'
    enabled: bool = True
    risk_level: str = 'readonly'
    requires_approval: bool = False
    timeout_seconds: int = 15
    admin_input_schema: type[BaseModel] | None = None
    internal: bool = False


class ToolRegistry:
    def __init__(self):
        self._tools = {}

    def register(self, tool: Tool):
        platform_build = (tool.resource_scope == 'platform' and tool.name == 'prepare_image_build'
                          and tool.allowed_roles == frozenset({'admin'}))
        if (tool.name in self._tools or tool.risk_level not in ('readonly', 'write') or
                (tool.risk_level == 'write') != tool.requires_approval or
                (tool.risk_level == 'write' and tool.resource_scope != 'own' and not platform_build) or
                (tool.resource_scope == 'platform' and tool.allowed_roles != frozenset({'admin'}))):
            raise ValueError('Duplicate or invalid tool policy')
        self._tools[tool.name] = tool

    def get(self, name):
        return self._tools.get(name)

    def all_tools(self):
        return list(self._tools.values())

    def enabled_tools(self):
        return [tool for tool in self._tools.values() if tool.enabled]

    def visible(self, roles):
        return [tool for tool in self.enabled_tools() if not tool.internal and tool.allowed_roles.intersection(roles)]
