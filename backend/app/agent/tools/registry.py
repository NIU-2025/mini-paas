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

    @property
    def capability(self):
        from .capabilities import capability
        return capability(self)


class ToolRegistry:
    def __init__(self):
        self._tools = {}

    def register(self, tool: Tool):
        from app.schemas.platform_action import WRITES, scope, approval_only
        platform_action = tool.name in WRITES
        if platform_action or tool.resource_scope in ('platform_controller', 'platform_pod'):
            if not (platform_action and tool.resource_scope == scope(tool.name) and tool.requires_approval
                    and tool.allowed_roles == frozenset({'admin'}) and tool.input_schema is WRITES[tool.name][1]
                    and tool.handler is approval_only and not tool.internal):
                raise ValueError('Invalid platform policy')
        platform_build = (tool.resource_scope == 'platform' and tool.name == 'prepare_image_build'
                          and tool.allowed_roles == frozenset({'admin'}))
        if (tool.name in self._tools or tool.risk_level not in ('readonly', 'write') or
                (tool.risk_level == 'write') != tool.requires_approval or
                (tool.risk_level == 'write' and tool.resource_scope != 'own' and not platform_build and not platform_action) or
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
