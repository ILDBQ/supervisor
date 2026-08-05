"""测试插件系统"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from pathlib import Path
from core.plugin import PluginManager, Plugin, PluginInfo, PluginManifest, PluginLoadError
from adapters.base import BaseAdapter, Capability
from core.security import SecurityRule


class TestPluginManager:
    @pytest.fixture
    def manager(self):
        return PluginManager(plugin_dirs=[
            str(Path(__file__).parent.parent / "plugins"),
        ])

    def test_discover(self, manager):
        """发现 plugins/ 目录下的插件"""
        found = manager.discover()
        assert len(found) >= 1
        # 应该能找到 hello_world.py
        names = [f.stem for f in found]
        assert "hello_world" in names

    def test_load_hello_world(self, manager):
        """加载 hello_world 插件"""
        path = Path(__file__).parent.parent / "plugins" / "hello_world.py"
        assert path.exists()
        plugin = manager.load(path)
        assert plugin is not None
        info = plugin.get_info()
        assert info.name == "hello_world"
        assert info.version == "1.0.0"

    def test_plugin_adapters(self, manager):
        """插件应提供适配器"""
        path = Path(__file__).parent.parent / "plugins" / "hello_world.py"
        plugin = manager.load(path)
        adapters = plugin.get_adapters()
        assert len(adapters) == 1
        assert adapters[0].name == "hello_world"

    def test_plugin_security_rules(self, manager):
        """插件应提供安全规则"""
        path = Path(__file__).parent.parent / "plugins" / "hello_world.py"
        plugin = manager.load(path)
        rules = plugin.get_security_rules()
        assert len(rules) == 1
        assert "hello" in rules[0].pattern

    def test_load_all(self, manager):
        """批量加载所有插件"""
        manifests = manager.load_all()
        assert "hello_world" in manifests

    def test_list_plugins(self, manager):
        """列出已加载的插件"""
        manager.load_all()
        plugins = manager.list_plugins()
        assert "hello_world" in plugins
        info = plugins["hello_world"]
        assert info.version == "1.0.0"

    def test_get_manifest(self, manager):
        """获取插件清单"""
        manager.load_all()
        manifest = manager.get_manifest("hello_world")
        assert manifest is not None
        assert len(manifest.adapters) == 1

    def test_unload(self, manager):
        """卸载插件"""
        manager.load_all()
        assert "hello_world" in manager.list_plugins()
        result = manager.unload("hello_world")
        assert result is True
        assert "hello_world" not in manager.list_plugins()

    def test_unload_nonexistent(self, manager):
        """卸载不存在的插件"""
        result = manager.unload("nonexistent")
        assert result is False

    def test_get_all_adapters(self, manager):
        """收集所有插件适配器"""
        manager.load_all()
        adapters = manager.get_all_adapters()
        assert len(adapters) >= 1
        assert any(a.name == "hello_world" for a in adapters)

    def test_get_all_security_rules(self, manager):
        """收集所有插件安全规则"""
        manager.load_all()
        rules = manager.get_all_security_rules()
        assert len(rules) >= 1

    def test_load_invalid_file(self, manager):
        """加载无效文件应报错"""
        path = Path(__file__).parent.parent / "tests" / "test_plugin.py"
        with pytest.raises(PluginLoadError):
            manager.load(path)

    def test_plugin_manifest(self, manager):
        """插件清单应包含所有必要字段"""
        path = Path(__file__).parent.parent / "plugins" / "hello_world.py"
        plugin = manager.load(path)
        manifest = plugin.get_manifest()
        assert isinstance(manifest, PluginManifest)
        assert manifest.info.name == "hello_world"
        assert isinstance(manifest.adapters, list)
        assert isinstance(manifest.security_rules, list)


class TestPluginInfo:
    def test_defaults(self):
        info = PluginInfo(name="test")
        assert info.version == "0.1.0"
        assert info.enabled is True

    def test_full(self):
        info = PluginInfo(
            name="test", version="2.0.0",
            description="desc", author="me",
            enabled=False,
        )
        assert info.name == "test"
        assert info.version == "2.0.0"
        assert info.enabled is False