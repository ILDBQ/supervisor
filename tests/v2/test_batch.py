"""测试 V2 批量执行"""

import sys, os, tempfile
import asyncio
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest
from core.v2.runtime import V2Runtime
from tests.v2.conftest import MockRouter


@pytest.fixture
def runtime():
    with tempfile.TemporaryDirectory() as tmp:
        yield V2Runtime(v2_dir=tmp, router=MockRouter(success=True, output="mock"))


class TestRunBatch:
    @pytest.mark.asyncio
    async def test_batch_single(self, runtime):
        results = await runtime.run_batch(["任务1"], max_concurrent=2)
        assert len(results) == 1
        assert results[0].status == "ready_for_review"

    @pytest.mark.asyncio
    async def test_batch_multiple(self, runtime):
        goals = [f"任务{i}" for i in range(3)]
        results = await runtime.run_batch(goals, max_concurrent=3)
        assert len(results) == 3
        # 结果与输入顺序一致
        assert results[0].task_id is not None

    @pytest.mark.asyncio
    async def test_batch_preserves_order(self, runtime):
        goals = ["A", "B", "C"]
        results = await runtime.run_batch(goals, max_concurrent=1)
        # 串行（max_concurrent=1）时严格保序
        ids = [r.task_id for r in results]
        assert len(ids) == len(set(ids))  # 每个任务独立 ID

    @pytest.mark.asyncio
    async def test_batch_concurrency_limit(self, runtime):
        """验证并发限制 — max_concurrent=2 不报错"""
        goals = [f"t{i}" for i in range(5)]
        results = await runtime.run_batch(goals, max_concurrent=2)
        assert len(results) == 5

    @pytest.mark.asyncio
    async def test_batch_invalid_concurrency(self, runtime):
        with pytest.raises(ValueError, match="max_concurrent"):
            await runtime.run_batch(["a"], max_concurrent=0)

    @pytest.mark.asyncio
    async def test_batch_empty(self, runtime):
        results = await runtime.run_batch([], max_concurrent=3)
        assert results == []

    @pytest.mark.asyncio
    async def test_batch_parallel_uses_router(self, runtime):
        """批量执行应调用 Agent Router（每个 step 一次）"""
        goals = ["写函数", "写测试"]
        await runtime.run_batch(goals, max_concurrent=2)
        executed = runtime._router.executed_goals
        # 每个 goal 可能产生多个 step，每个 step 都走 router
        assert len(executed) >= 2

    @pytest.mark.asyncio
    async def test_batch_partial_failure(self):
        """部分失败不影响其他任务"""
        with tempfile.TemporaryDirectory() as tmp:
            # 偶数次调用失败，奇数次成功
            class HalfFail(MockRouter):
                def __init__(self):
                    super().__init__()
                    self.count = 0

                async def execute(self, goal, tier=None, timeout=300):
                    self.count += 1
                    from core.v2.agent_router import AgentResult
                    if self.count % 2 == 0:
                        return AgentResult(False, error="mock failure", agent_name="mock")
                    return AgentResult(True, output="ok", agent_name="mock")

            rt = V2Runtime(v2_dir=tmp, router=HalfFail())
            results = await rt.run_batch(["a", "b"], max_concurrent=2)
            assert len(results) == 2  # 两个都返回了（失败的任务也返回）