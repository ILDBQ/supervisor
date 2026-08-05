"""插件系统 — 发现、加载、生命周期管理"""

from __future__ import annotations

import importlib.util
import inspect
import logging
import os
import sys
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from adapters.base import BaseAdapter
from core.security import SecurityRule


@dataclass
class PluginInfo:
    """插件元信息"""
    name: str
    version: str = "0.1.0"
    description: str = ""
    author: str = ""
    enabled: bool = True


@dataclass
class PluginManifest:
    """插件加载清单"""
    info: PluginInfo
    adapters: list[BaseAdapter] = field(default_factory=list)
    security_rules: list[SecurityRule] = field(default_factory=list)
    cli_commands: list[dict] = field(default_factory=list)
    hooks: dict[str, callable] = field(default_factory=dict)


class Plugin(ABC):
    """插件基类 — 所有插件必须继承此类"""

    @abstractmethod
    def get_info(self) -> PluginInfo:
        """返回插件信息"""
        ...

    def on_load(self) -> None:
        """插件加载时调用"""
        pass

    def on_unload(self) -> None:
        """插件卸载时调用"""
        pass

    def get_adapters(self) -> list[BaseAdapter]:
        """返回自定义适配器"""
        return []

    def get_security_rules(self) -> list[SecurityRule]:
        """返回自定义安全规则"""
        return []

    def get_manifest(self) -> PluginManifest:
        """返回完整插件清单"""
        return PluginManifest(
            info=self.get_info(),
            adapters=self.get_adapters(),
            security_rules=self.get_security_rules(),
        )


class PluginLoadError(Exception):
    """插件加载错误"""
    pass


class PluginManager:
    """插件管理器 — 发现、加载、生命周期"""

    def __init__(self, plugin_dirs: list[str] | None = None):
        self.plugin_dirs = plugin_dirs or [
            str(Path.home() / ".supervisor" / "plugins"),
            str(Path(__file__).parent.parent / "plugins"),
        ]
        self._plugins: dict[str, Plugin] = {}
        self._manifests: dict[str, PluginManifest] = {}

    # ── 发现 ──────────────────────────────────────────

    def discover(self) -> list[Path]:
        """发现所有可用的插件文件"""
        found: list[Path] = []
        for d in self.plugin_dirs:
            p = Path(d)
            if not p.exists():
                continue
            for f in p.iterdir():
                if f.suffix == ".py" and f.stem != "__init__":
                    found.append(f)
                elif f.is_dir() and (f / "__init__.py").exists():
                    found.append(f)
        return found

    # ── 加载 ──────────────────────────────────────────

    def load(self, path: Path) -> Plugin:
        """加载单个插件"""
        try:
            if path.is_dir():
                return self._load_directory(path)
            else:
                return self._load_file(path)
        except Exception as e:
            raise PluginLoadError(f"加载插件失败 {path}: {e}")

    def _load_file(self, path: Path) -> Plugin:
        """从 .py 文件加载插件"""
        module_name = f"plugin_{path.stem}"
        spec = importlib.util.spec_from_file_location(module_name, str(path))
        if not spec or not spec.loader:
            raise PluginLoadError(f"无法加载模块: {path}")

        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)

        # 查找 register() 函数
        if not hasattr(module, "register"):
            raise PluginLoadError(f"插件缺少 register() 函数: {path}")

        plugin = module.register()
        if not isinstance(plugin, Plugin):
            raise PluginLoadError(f"register() 必须返回 Plugin 实例: {path}")

        return plugin

    def _load_directory(self, path: Path) -> Plugin:
        """从目录加载插件"""
        init_file = path / "__init__.py"
        module_name = f"plugin_{path.name}"
        spec = importlib.util.spec_from_file_location(module_name, str(init_file))
        if not spec or not spec.loader:
            raise PluginLoadError(f"无法加载模块: {init_file}")

        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)

        if hasattr(module, "register"):
            plugin = module.register()
            if isinstance(plugin, Plugin):
                return plugin

        raise PluginLoadError(f"插件目录缺少 register() 函数: {path}")

    # ── 批量加载 ──────────────────────────────────────

    def load_all(self) -> dict[str, PluginManifest]:
        """发现并加载所有插件"""
        for path in self.discover():
            try:
                plugin = self.load(path)
                info = plugin.get_info()
                if info.name in self._plugins:
                    logging.warning(f"插件名重复: {info.name}，跳过 {path}")
                    continue

                # 调用生命周期
                plugin.on_load()
                manifest = plugin.get_manifest()
                manifest.info.enabled = True

                self._plugins[info.name] = plugin
                self._manifests[info.name] = manifest
                logging.info(f"插件已加载: {info.name} ({info.version})")
            except PluginLoadError as e:
                logging.error(f"插件加载失败 {path}: {e}")

        return self._manifests

    # ── 卸载 ──────────────────────────────────────────

    def unload(self, name: str) -> bool:
        """卸载指定插件"""
        plugin = self._plugins.pop(name, None)
        if not plugin:
            return False
        try:
            plugin.on_unload()
        except Exception as e:
            logging.warning(f"插件卸载时出错 {name}: {e}")
        self._manifests.pop(name, None)
        logging.info(f"插件已卸载: {name}")
        return True

    # ── 查询 ──────────────────────────────────────────

    def get_plugin(self, name: str) -> Plugin | None:
        return self._plugins.get(name)

    def get_manifest(self, name: str) -> PluginManifest | None:
        return self._manifests.get(name)

    def list_plugins(self) -> dict[str, PluginInfo]:
        return {
            name: manifest.info
            for name, manifest in self._manifests.items()
        }

    def get_all_adapters(self) -> list[BaseAdapter]:
        """收集所有插件注册的适配器"""
        adapters = []
        for manifest in self._manifests.values():
            adapters.extend(manifest.adapters)
        return adapters

    def get_all_security_rules(self) -> list[SecurityRule]:
        """收集所有插件注册的安全规则"""
        rules = []
        for manifest in self._manifests.values():
            rules.extend(manifest.security_rules)
        return rules