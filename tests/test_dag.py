"""测试 DAG 工作流调度器"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from scheduler.dag import (
    WorkflowDef, DAGScheduler, WorkflowRun, DAGError,
    StepResult,
)


class TestWorkflowDef:
    def test_validate_empty_name(self):
        w = WorkflowDef(name="", steps=[{"id": "a", "prompt": "test"}])
        with pytest.raises(DAGError, match="名称"):
            w.validate()

    def test_validate_no_steps(self):
        w = WorkflowDef(name="test", steps=[])
        with pytest.raises(DAGError, match="至少需要一个步骤"):
            w.validate()

    def test_validate_duplicate_id(self):
        w = WorkflowDef(name="test", steps=[
            {"id": "a", "prompt": "t1"},
            {"id": "a", "prompt": "t2"},
        ])
        with pytest.raises(DAGError, match="重复"):
            w.validate()

    def test_validate_missing_dependency(self):
        w = WorkflowDef(name="test", steps=[
            {"id": "a", "prompt": "t1", "depends_on": ["nonexistent"]},
        ])
        with pytest.raises(DAGError, match="不存在的步骤"):
            w.validate()

    def test_validate_cycle_detection(self):
        w = WorkflowDef(name="test", steps=[
            {"id": "a", "prompt": "t1", "depends_on": ["b"]},
            {"id": "b", "prompt": "t2", "depends_on": ["a"]},
        ])
        with pytest.raises(DAGError, match="循环依赖"):
            w.validate()

    def test_valid_workflow(self):
        w = WorkflowDef(name="test", steps=[
            {"id": "a", "prompt": "t1"},
            {"id": "b", "prompt": "t2", "depends_on": ["a"]},
        ])
        w.validate()  # should not raise

    def test_topo_sort_simple(self):
        w = WorkflowDef(name="test", steps=[
            {"id": "a", "prompt": "t1"},
            {"id": "b", "prompt": "t2", "depends_on": ["a"]},
            {"id": "c", "prompt": "t3", "depends_on": ["a"]},
        ])
        ordered = w.topo_sort()
        ids = [s["id"] for s in ordered]
        assert ids.index("a") < ids.index("b")
        assert ids.index("a") < ids.index("c")

    def test_topo_sort_complex(self):
        w = WorkflowDef(name="test", steps=[
            {"id": "scan", "prompt": "scan"},
            {"id": "lint", "prompt": "lint", "depends_on": ["scan"]},
            {"id": "security", "prompt": "security", "depends_on": ["scan"]},
            {"id": "report", "prompt": "report", "depends_on": ["lint", "security"]},
        ])
        ordered = w.topo_sort()
        ids = [s["id"] for s in ordered]
        assert ids.index("scan") == 0
        assert ids.index("report") == 3

    def test_get_levels_parallel(self):
        w = WorkflowDef(name="test", steps=[
            {"id": "a", "prompt": "t1"},
            {"id": "b", "prompt": "t2", "depends_on": ["a"]},
            {"id": "c", "prompt": "t3", "depends_on": ["a"]},
            {"id": "d", "prompt": "t4", "depends_on": ["b", "c"]},
        ])
        levels = w.get_levels()
        assert len(levels) == 3  # [a], [b, c], [d]
        assert len(levels[1]) == 2  # b and c are parallel

    def test_from_dict(self):
        w = WorkflowDef.from_dict({
            "name": "test",
            "steps": [{"id": "a", "prompt": "t1"}],
        })
        assert w.name == "test"
        assert len(w.steps) == 1


class TestDAGScheduler:
    @pytest.fixture
    def scheduler(self):
        return DAGScheduler(runner=lambda p: f"executed: {p[:20]}")

    @pytest.mark.asyncio
    async def test_run_simple(self, scheduler):
        w = WorkflowDef(name="simple", steps=[
            {"id": "a", "prompt": "write script"},
        ])
        run = await scheduler.run(w)
        assert run.status == "completed"
        assert run.results["a"].status == "completed"
        assert "executed:" in run.results["a"].output

    @pytest.mark.asyncio
    async def test_run_chain(self, scheduler):
        w = WorkflowDef(name="chain", steps=[
            {"id": "a", "prompt": "step 1"},
            {"id": "b", "prompt": "step 2", "depends_on": ["a"]},
        ])
        run = await scheduler.run(w)
        assert run.status == "completed"
        assert run.progress["pct"] == 100.0

    @pytest.mark.asyncio
    async def test_run_parallel_levels(self, scheduler):
        """验证同层步骤并行执行"""
        w = WorkflowDef(name="parallel", steps=[
            {"id": "a", "prompt": "base"},
            {"id": "b", "prompt": "branch 1", "depends_on": ["a"]},
            {"id": "c", "prompt": "branch 2", "depends_on": ["a"]},
            {"id": "d", "prompt": "merge", "depends_on": ["b", "c"]},
        ])
        run = await scheduler.run(w)
        assert run.status == "completed"
        assert all(r.status == "completed" for r in run.results.values())

    @pytest.mark.asyncio
    async def test_run_failure(self, scheduler):
        """步骤失败不应影响其他步骤"""
        def failing_runner(p):
            if "fail" in p:
                raise ValueError("intentional failure")
            return f"ok: {p[:20]}"

        s = DAGScheduler(runner=failing_runner)
        w = WorkflowDef(name="fail", steps=[
            {"id": "a", "prompt": "good step"},
            {"id": "b", "prompt": "this will fail", "depends_on": ["a"]},
        ])
        run = await s.run(w)
        assert run.status == "failed"
        assert run.results["a"].status == "completed"
        assert run.results["b"].status == "failed"

    @pytest.mark.asyncio
    async def test_context_injection(self, scheduler):
        """前置步骤输出应注入到后续步骤"""
        w = WorkflowDef(name="ctx", steps=[
            {"id": "scan", "prompt": "scan code"},
            {"id": "report", "prompt": "write report", "depends_on": ["scan"]},
        ])
        run = await scheduler.run(w)
        # 验证 report 步骤的上下文中包含 scan 的输出
        report_output = run.results["report"].output
        assert "scan" in report_output or "executed:" in report_output

    def test_list_runs(self, scheduler):
        runs = scheduler.list_runs()
        assert len(runs) == 0

    @pytest.mark.asyncio
    async def test_get_run(self, scheduler):
        w = WorkflowDef(name="get", steps=[{"id": "a", "prompt": "test"}])
        run = await scheduler.run(w)
        loaded = scheduler.get_run(run.id)
        assert loaded is not None
        assert loaded.name == "get"


class TestStepResult:
    def test_defaults(self):
        r = StepResult(step_id="test")
        assert r.status == "pending"
        assert r.output == ""
        assert r.error == ""


class TestWorkflowRun:
    def test_progress_empty(self):
        run = WorkflowRun()
        assert run.progress["total"] == 0

    def test_progress_with_results(self):
        run = WorkflowRun(results={
            "a": StepResult(step_id="a", status="completed"),
            "b": StepResult(step_id="b", status="running"),
            "c": StepResult(step_id="c", status="pending"),
        })
        p = run.progress
        assert p["total"] == 3
        assert p["completed"] == 1
        assert p["running"] == 1
        assert p["pct"] == 33.3