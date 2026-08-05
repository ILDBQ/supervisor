"""测试 Planner"""

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest
from core.v2.planner import Planner, PlannerResult
from core.v2.models import Task, Step
from core.v2.state_machine import StepStatus


class TestPlanner:
    @pytest.fixture
    def planner(self):
        return Planner()

    def test_create_plan_simple(self, planner):
        task = Task(goal="echo hello")
        result = planner.create_plan(task)
        assert result.plan is not None
        assert len(result.steps) >= 2  # plan + execute
        assert result.plan.task_id == task.id

    def test_create_plan_coding(self, planner):
        task = Task(goal="写一个 Python 快速排序函数")
        result = planner.create_plan(task)
        labels = [s.label for s in result.steps]
        assert "plan" in labels
        assert "code" in labels
        assert "test" in labels

    def test_create_plan_debug(self, planner):
        task = Task(goal="修复登录页面的 bug")
        result = planner.create_plan(task)
        labels = [s.label for s in result.steps]
        assert "debug" in labels

    def test_create_plan_security(self, planner):
        task = Task(goal="审计项目中的安全漏洞")
        result = planner.create_plan(task)
        labels = [s.label for s in result.steps]
        assert "security-review" in labels

    def test_create_plan_review(self, planner):
        task = Task(goal="审查这段代码的质量")
        result = planner.create_plan(task)
        labels = [s.label for s in result.steps]
        assert "code-review" in labels

    def test_create_plan_document(self, planner):
        task = Task(goal="给项目编写 README 文档")
        result = planner.create_plan(task)
        labels = [s.label for s in result.steps]
        assert "document" in labels

    def test_create_plan_refactor(self, planner):
        task = Task(goal="重构用户模块的代码")
        result = planner.create_plan(task)
        labels = [s.label for s in result.steps]
        assert "code" in labels

    def test_create_plan_multi_step(self, planner):
        task = Task(goal="写一个 Web 服务器并编写测试和文档")
        result = planner.create_plan(task)
        assert len(result.steps) >= 3

    def test_dependency_chain(self, planner):
        task = Task(goal="写一个排序函数")
        result = planner.create_plan(task)
        # 验证依赖关系
        step_map = {s.label: s for s in result.steps}
        if "code" in step_map:
            assert "plan" in step_map["code"].depends_on
        if "test" in step_map:
            assert "code" in step_map["test"].depends_on or \
                   "plan" in step_map["test"].depends_on

    def test_planner_result(self, planner):
        task = Task(goal="test")
        result = planner.create_plan(task)
        assert isinstance(result, PlannerResult)
        assert result.rationale is not None

    def test_detect_capabilities(self, planner):
        caps = planner._detect_capabilities("写一个 Python 函数并测试")
        assert "coding" in caps
        assert "test" in caps

    def test_detect_capabilities_general_only(self, planner):
        caps = planner._detect_capabilities("你好")
        assert caps == ["general"]

    def test_step_has_acceptance_criteria(self, planner):
        task = Task(goal="写代码")
        result = planner.create_plan(task)
        for s in result.steps:
            assert len(s.acceptance) > 0, f"Step {s.label} 缺少验收标准"