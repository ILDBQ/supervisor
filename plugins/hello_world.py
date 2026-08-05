"""示例插件 — Hello World 适配器"""

from core.plugin import Plugin, PluginInfo
from adapters.base import BaseAdapter, Capability, TaskResult
from core.security import SecurityRule
from core.task import Task


class HelloWorldAdapter(BaseAdapter):
    """一个简单的示例适配器，总是返回 Hello World"""
    name = "hello_world"
    display_name = "Hello World"
    capabilities = [
        Capability("greeting", "打招呼"),
        Capability("general", "通用任务"),
    ]
    timeout = 10

    async def run(self, task: Task) -> TaskResult:
        return TaskResult(
            success=True,
            output=f"Hello from plugin! Your prompt was: {task.prompt}",
        )


class HelloWorldPlugin(Plugin):
    """示例插件"""

    def get_info(self) -> PluginInfo:
        return PluginInfo(
            name="hello_world",
            version="1.0.0",
            description="示例插件 — 注册一个 Hello World 适配器",
            author="Supervisor",
        )

    def get_adapters(self) -> list[BaseAdapter]:
        return [HelloWorldAdapter()]

    def get_security_rules(self) -> list[SecurityRule]:
        return [
            SecurityRule(
                pattern=r"hello\s+world",
                action="warn",
                description="Hello World 安全规则示例",
            ),
        ]


def register() -> Plugin:
    return HelloWorldPlugin()