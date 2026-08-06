"""测试 V2 取消与重试"""

import sys, os, tempfile
import asyncio
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest
from core.v2.runtime import V2Runtime
from core.v2.models import Task
from core.v2.state_machine import TaskStatus
from tests.v2.conftest import MockRouter


@pytest.fixture
def runtime():
    with tempfile.TemporaryDirectory() as tmp:
        yield V2Runtime(v2_dir=tmp, router=MockRouter(success=True, output="mock"))


class SlowRouter(MockRouter):
    """执行很慢的 router — 用于测试取消"""

    async def execute(self, goal, tier=None, timeout=300):
        self.executed_goals.append(goal)
        await asyncio.sleep(30)  # 挂起 30s
        from core.v2.agent_router import AgentResult
        return AgentResult(True, output="done", agent_name="mock")


class TestSubmit:
    @pytest.mark.asyncio
    async def test_submit_returns_id(self, runtime):
        task_id = runtime.submit("后台任务")
        assert task_id is not None
        assert task_id in runtime.running_task_ids()

    @pytest.mark.asyncio
    async def test_submit_tracks_running(self, runtime):
        runtime.submit("任务A")
        runtime.submit("任务B")
        assert len(runtime.running_task_ids()) == 2


class TestCancel:
    @pytest.mark.asyncio
    async def test_cancel_running_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            rt = V2Runtime(v2_dir=tmp, router=SlowRouter())
            task_id = rt.submit("长任务")
            await asyncio.sleep(0.3)  # 确保已启动

            assert task_id in rt.running_task_ids()
            success = await rt.cancel_task(task_id)
            assert success
            assert task_id not in rt.running_task_ids()

            # 状态应为 CANCELLED
            task = rt.load_task(task_id)
            assert task is not None
            assert task.status == TaskStatus.CANCELLED

    @pytest.mark.asyncio
    async def test_cancel_nonexistent(self, runtime):
        success = await runtime.cancel_task("nonexistent")
        assert not success

    @pytest.mark.asyncio
    async def test_cancel_completed_task(self, runtime):
        """取消已完成的任务应返回 True 但状态不变"""
        task_id = runtime.submit("快任务")
        # 等它跑完
        running = runtime._running.get(task_id)
        if running:
            await running
        success = await runtime.cancel_task(task_id)
        assert success


class TestRetry:
    @pytest.mark.asyncio
    async def test_retry_task(self, runtime):
        # 先跑一个任务
        task_id = runtime.submit("要重试的任务")
        running = runtime._running.get(task_id)
        if running:
            await running

        # 重试
        new_id = await runtime.retry_task(task_id)
        assert new_id == task_id  # 复用 id

    @pytest.mark.asyncio
    async def test_retry_nonexistent(self, runtime):
        new_id = await runtime.retry_task("nonexistent")
        assert new_id is None

    @pytest.mark.asyncio
    async def test_retry_running_task_rejected(self):
        """仍在运行的任务不能重试"""
        with tempfile.TemporaryDirectory() as tmp:
            rt = V2Runtime(v2_dir=tmp, router=SlowRouter())
            task_id = rt.submit("运行中的任务")
            await asyncio.sleep(0.2)
            new_id = await rt.retry_task(task_id)
            assert new_id is None  # 不能重试运行中的任务


class TestStatePersistence:
    @pytest.mark.asyncio
    async def test_cancel_persists(self):
        """取消状态应持久化到磁盘"""
        with tempfile.TemporaryDirectory() as tmp:
            rt = V2Runtime(v2_dir=tmp, router=SlowRouter())
            task_id = rt.submit("持久化取消")
            await asyncio.sleep(0.2)
            await rt.cancel_task(task_id)

            # 新实例加载
            rt2 = V2Runtime(v2_dir=tmp)
            task = rt2.load_task(task_id)
            assert task is not None
            assert task.status == TaskStatus.CANCELLED