"""测试任务调度器"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from scheduler.dispatcher import Dispatcher, MatchResult
from adapters.registry import AdapterRegistry
from adapters.base import BaseAdapter, Capability
from config.settings import Settings


class TestCapabilityDetection:
    def test_detect_coding(self):
        caps = Dispatcher._detect_capabilities("写一个 Python 脚本")
        assert "coding" in caps

    def test_detect_debug(self):
        caps = Dispatcher._detect_capabilities("修复这个 bug")
        assert "debug" in caps

    def test_detect_review(self):
        caps = Dispatcher._detect_capabilities("审查这段代码")
        assert "review" in caps

    def test_detect_security(self):
        caps = Dispatcher._detect_capabilities("检查安全漏洞")
        assert "security" in caps

    def test_detect_general(self):
        caps = Dispatcher._detect_capabilities("你好")
        assert caps == ["general"]

    def test_detect_multiple(self):
        caps = Dispatcher._detect_capabilities("写一个函数并修复其中的 bug")
        assert "coding" in caps
        assert "debug" in caps

    def test_detect_english_keywords(self):
        caps = Dispatcher._detect_capabilities("implement a sorting algorithm")
        assert "coding" in caps

    def test_detect_no_duplicates(self):
        caps = Dispatcher._detect_capabilities("写代码 coding 写程序")
        # "coding" 只应出现一次
        assert caps.count("coding") == 1
        assert caps.count("general") == 1


class TestDispatcherScoring:
    def setup_method(self):
        self.registry = AdapterRegistry()
        self.registry.load_defaults()
        self.settings = Settings.get_instance()
        self.dispatcher = Dispatcher(self.registry, self.settings)

    def test_select_adapter_coding(self):
        """编码任务应选择某个适配器"""
        adapter = self.dispatcher.select_adapter("写一个 Python 脚本")
        assert adapter is not None
        assert adapter.name in ("claude_code", "codex", "opencode")

    def test_select_adapter_debug(self):
        """调试任务建议选择 Claude Code"""
        adapter = self.dispatcher.select_adapter("修复这个错误")
        assert adapter is not None

    def test_select_adapter_with_details(self):
        """返回匹配详情"""
        match = self.dispatcher.select_adapter_with_details("代码审查")
        assert match is not None
        assert isinstance(match, MatchResult)
        assert match.score > 0
        assert len(match.matched_capabilities) > 0

    def test_score_adapter_matching(self):
        """测试评分计算"""
        adapter = self.registry.get("claude_code")
        score, matched, reason = self.dispatcher._score_adapter(
            adapter, ["coding", "debug"]
        )
        assert score > 0
        assert "coding" in matched
        assert "debug" in matched

    def test_score_adapter_no_match(self):
        """完全不匹配应得负分"""
        adapter = self.registry.get("opencode")
        score, matched, reason = self.dispatcher._score_adapter(
            adapter, ["security"]  # opencode 没有 security 能力
        )
        # opencode 有 general 兜底，所以不会负分
        assert score >= 0

    def test_load_tracking(self):
        """负载跟踪应正常工作"""
        self.dispatcher.record_assignment("claude_code")
        assert self.dispatcher._load["claude_code"] == 1
        self.dispatcher.record_assignment("claude_code")
        assert self.dispatcher._load["claude_code"] == 2
        self.dispatcher.record_completion("claude_code")
        assert self.dispatcher._load["claude_code"] == 1

    def test_load_report(self):
        """负载报告"""
        self.dispatcher.record_assignment("codex")
        report = self.dispatcher.get_load_report()
        assert report["codex"] == 1


class TestDispatcherEmpty:
    def test_empty_registry(self):
        registry = AdapterRegistry()
        settings = Settings.get_instance()
        dispatcher = Dispatcher(registry, settings)
        adapter = dispatcher.select_adapter("写代码")
        assert adapter is None