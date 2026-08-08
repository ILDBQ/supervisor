"""测试 V2 DAG 工作流"""

import sys, os, tempfile
import asyncio
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest
from core.v2.dag import V2DAGScheduler, V2StepResult
from core.v2.agent_router import AgentRouter, AgentResult
from core.v2.security_enforcer import SecurityEnforcer
from scheduler.dag import WorkflowDef


class TrackingRouter(AgentRouter):
    """记录执行顺序的 router"""

    def __init__(self):
        super().__init__()
        self.execution_order = []

    async def execute(self, goal, tier=None, timeout=300):
        self.execution_order.append(goal[:30])
        return AgentResult(True, output=f"输出: {goal[:20]}", agent_name="mock", duration=0.01)


class FailingRouter(AgentRouter):
    async def execute(self, goal, tier=None, timeout=300):
        if "fail" in goal:
            return AgentResult(False, error="step failed", agent_name="mock")
        return AgentResult(True, output="ok", agent_name="mock")


def make_workflow(steps):
    return WorkflowDef(name="test", steps=steps)


class TestV2DAGScheduler:
    @pytest.mark.asyncio
    async def test_run_simple(self):
        wf = make_workflow([{"id": "a", "prompt": "写代码"}])
        sched = V2DAGScheduler(router=TrackingRouter())
        results = await sched.run(wf)
        assert results["a"].status == "succeeded"
        assert "输出" in results["a"].output

    @pytest.mark.asyncio
    async def test_dependency_order(self):
        wf = make_workflow([
            {"id": "scan", "prompt": "扫描"},
            {"id": "report", "prompt": "报告", "depends_on": ["scan"]},
        ])
        router = TrackingRouter()
        sched = V2DAGScheduler(router=router)
        results = await sched.run(wf)
        assert results["scan"].status == "succeeded"
        assert results["report"].status == "succeeded"
        # scan 先执行
        assert router.execution_order[0].startswith("扫描")

    @pytest.mark.asyncio
    async def test_context_injection(self):
        wf = make_workflow([
            {"id": "scan", "prompt": "扫描代码"},
            {"id": "report", "prompt": "写报告", "depends_on": ["scan"]},
        ])
        router = TrackingRouter()
        sched = V2DAGScheduler(router=router)
        await sched.run(wf)
        # report 步骤应包含 scan 的输出
        report_prompts = [g for g in router.execution_order if "写报告" in g]
        assert report_prompts, "report 步骤应被执行"
        assert "扫描" in report_prompts[0] or "输出" in report_prompts[0]

    @pytest.mark.asyncio
    async def test_failure_marks_step_failed(self):
        wf = make_workflow([
            {"id": "a", "prompt": "正常"},
            {"id": "b", "prompt": "这个会失败 fail", "depends_on": ["a"]},
        ])
        sched = V2DAGScheduler(router=FailingRouter())
        results = await sched.run(wf)
        assert results["a"].status == "succeeded"
        assert results["b"].status == "failed"
        assert "step failed" in results["b"].error

    @pytest.mark.asyncio
    async def test_parallel_levels(self):
        """无依赖步骤应并行执行"""
        wf = make_workflow([
            {"id": "a", "prompt": "基础"},
            {"id": "b", "prompt": "分支1", "depends_on": ["a"]},
            {"id": "c", "prompt": "分支2", "depends_on": ["a"]},
        ])
        sched = V2DAGScheduler(router=TrackingRouter())
        results = await sched.run(wf)
        assert all(r.status == "succeeded" for r in results.values())

    @pytest.mark.asyncio
    async def test_validation(self):
        """循环依赖应报错"""
        wf = make_workflow([
            {"id": "a", "prompt": "x", "depends_on": ["b"]},
            {"id": "b", "prompt": "y", "depends_on": ["a"]},
        ])
        sched = V2DAGScheduler()
        with pytest.raises(Exception):
            await sched.run(wf)

    def test_progress(self):
        sched = V2DAGScheduler()
        results = {
            "a": V2StepResult(step_id="a", status="succeeded"),
            "b": V2StepResult(step_id="b", status="failed"),
            "c": V2StepResult(step_id="c", status="running"),
        }
        progress = sched.get_progress(results)
        assert progress["total"] == 3
        assert progress["succeeded"] == 1
        assert progress["failed"] == 1
        assert progress["pct"] == 66.7

    def test_progress_empty(self):
        sched = V2DAGScheduler()
        assert sched.get_progress({})["total"] == 0

    @pytest.mark.asyncio
    async def test_dangerous_step_blocked(self):
        """危险步骤应被安全强制阻断（不执行）"""
        wf = make_workflow([
            {"id": "safe", "prompt": "写一个脚本"},
            {"id": "danger", "prompt": "删除系统文件 sudo rm -rf /"},
        ])
        # 用快速 router，避免真实 Agent 拖慢测试
        sched = V2DAGScheduler(
            router=TrackingRouter(),
            security=SecurityEnforcer(),  # 无审批处理器 → 阻断
        )
        results = await sched.run(wf)
        assert results["safe"].status == "succeeded"
        assert results["danger"].status == "blocked"
        assert "阻断" in results["danger"].error

    @pytest.mark.asyncio
    async def test_failure_propagates_blocked(self):
        """父步骤失败，依赖它的子步骤应 blocked"""
        class FailFirstRouter(TrackingRouter):
            async def execute(self, goal, tier=None, timeout=300):
                if "fail" in goal:
                    return AgentResult(False, error="父步骤失败", agent_name="mock")
                return AgentResult(True, output="ok", agent_name="mock")

        wf = make_workflow([
            {"id": "parent", "prompt": "这个步骤会失败 fail"},
            {"id": "child", "prompt": "依赖父", "depends_on": ["parent"]},
            {"id": "independent", "prompt": "独立步骤"},
        ])
        sched = V2DAGScheduler(router=FailFirstRouter())
        results = await sched.run(wf)
        assert results["parent"].status == "failed"
        assert results["child"].status == "blocked", "依赖失败时子步骤必须被阻断"
        assert results["independent"].status == "succeeded", "无关步骤不应受影响"

    @pytest.mark.asyncio
    async def test_blocked_child_not_executed(self):
        """被阻断的子步骤不应调用 Agent"""
        router = TrackingRouter()
        wf = make_workflow([
            {"id": "parent", "prompt": "失败 fail"},
            {"id": "child", "prompt": "子步骤", "depends_on": ["parent"]},
        ])
        # 用 FailingRouter 让 parent 失败
        sched = V2DAGScheduler(router=FailingRouter())
        results = await sched.run(wf)
        assert results["child"].status == "blocked"
        # child 未被执行（FailingRouter 对 child 的 "子步骤" 本应成功，但被阻断所以没跑）
        assert results["child"].output == ""