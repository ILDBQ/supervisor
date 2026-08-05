"""适配器注册中心 — 管理所有可用的适配器"""

from __future__ import annotations

from adapters.base import BaseAdapter, Capability
from adapters.claude_code import ClaudeCodeAdapter
from adapters.codex import CodexAdapter
from adapters.opencode import OpenCodeAdapter
from adapters.workbuddy import WorkBuddyAdapter


class AdapterRegistry:
    """适配器注册中心，管理所有适配器的生命周期"""

    def __init__(self):
        self._adapters: dict[str, BaseAdapter] = {}

    def register(self, adapter: BaseAdapter) -> None:
        """注册一个适配器"""
        self._adapters[adapter.name] = adapter

    def get(self, name: str) -> BaseAdapter | None:
        """按名称获取适配器"""
        return self._adapters.get(name)

    def get_all(self) -> list[BaseAdapter]:
        """获取所有已注册的适配器"""
        return list(self._adapters.values())

    def get_enabled(self) -> list[BaseAdapter]:
        """获取所有适配器（已启用标记由外部配置控制）"""
        return self.get_all()

    def find_by_capability(self, capability: str) -> list[BaseAdapter]:
        """按能力查找适配器，按优先级排序"""
        matched = []
        for adapter in self._adapters.values():
            for cap in adapter.capabilities:
                if cap.name == capability:
                    matched.append(adapter)
                    break
        return matched

    def unregister(self, name: str) -> None:
        """注销一个适配器"""
        self._adapters.pop(name, None)

    def load_defaults(self) -> None:
        """加载所有内置适配器"""
        self.register(ClaudeCodeAdapter())
        self.register(CodexAdapter())
        self.register(OpenCodeAdapter())
        self.register(WorkBuddyAdapter())

    @property
    def count(self) -> int:
        return len(self._adapters)