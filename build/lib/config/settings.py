"""配置管理 — 加载 YAML 配置文件"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml


class Settings:
    """全局配置管理器"""

    _instance: Settings | None = None

    def __init__(self, config_path: str | None = None):
        self.config_path = config_path or self._find_config()
        self._data: dict[str, Any] = self._load()

    @classmethod
    def get_instance(cls, config_path: str | None = None) -> Settings:
        if cls._instance is None:
            cls._instance = cls(config_path)
        return cls._instance

    @staticmethod
    def _find_config() -> str:
        """查找配置文件"""
        candidates = [
            "config.yaml",
            os.path.join(os.path.dirname(__file__), "..", "config.yaml"),
            os.path.expanduser("~/.supervisor/config.yaml"),
            os.path.expanduser("~/.supervisor.yaml"),
        ]
        for path in candidates:
            full = os.path.abspath(path)
            if os.path.exists(full):
                return full
        # 默认使用项目根目录下的 config.yaml
        return os.path.abspath("config.yaml")

    def _load(self) -> dict[str, Any]:
        """加载 YAML 配置"""
        path = Path(self.config_path)
        if not path.exists():
            return self._defaults()
        with open(path, encoding="utf-8") as f:
            return yaml.safe_load(f) or {}

    @staticmethod
    def _defaults() -> dict[str, Any]:
        return {
            "tools": {
                "claude_code": {"enabled": True, "priority": 1},
                "codex": {"enabled": True, "priority": 2},
                "opencode": {"enabled": True, "priority": 3},
                "workbuddy": {"enabled": False, "priority": 4},
            },
            "supervisor": {
                "max_retries": 3,
                "escalation_threshold": 2,
                "work_dir": "./workspace",
                "log_dir": "./logs",
            },
            "security": {"rules": [], "allowed_paths": []},
        }

    def get_tool_config(self, name: str) -> dict[str, Any]:
        """获取指定工具的配置"""
        tools = self._data.get("tools", {})
        return tools.get(name, {})

    def get_enabled_tools(self) -> list[tuple[str, dict[str, Any]]]:
        """获取所有已启用的工具配置，按优先级排序"""
        tools = self._data.get("tools", {})
        enabled = [
            (name, cfg) for name, cfg in tools.items()
            if cfg.get("enabled", False)
        ]
        enabled.sort(key=lambda x: x[1].get("priority", 99))
        return enabled

    def get_supervisor_config(self) -> dict[str, Any]:
        return self._data.get("supervisor", {})

    def get_security_rules(self) -> list[dict[str, Any]]:
        return self._data.get("security", {}).get("rules", [])

    def get_allowed_paths(self) -> list[str]:
        return self._data.get("security", {}).get("allowed_paths", [])

    @property
    def work_dir(self) -> str:
        return self.get_supervisor_config().get("work_dir", "./workspace")

    @property
    def log_dir(self) -> str:
        return self.get_supervisor_config().get("log_dir", "./logs")