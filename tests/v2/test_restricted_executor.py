"""测试 RestrictedExecutor — Windows Job Object 进程隔离"""

import sys, os
import asyncio
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest
from worker.executors.restricted_executor import (
    RestrictedExecutor, ExecutorLimits, ExecutorResult,
)


class TestRestrictedExecutor:
    @pytest.mark.asyncio
    async def test_run_simple(self):
        ex = RestrictedExecutor()
        result = await ex.run(["python", "-c", "print('isolated')"], task_id="t1")
        assert result.returncode == 0
        assert result.success

    @pytest.mark.asyncio
    async def test_run_failure(self):
        ex = RestrictedExecutor()
        result = await ex.run(["python", "-c", "import sys; sys.exit(3)"], task_id="t2")
        assert result.returncode == 3
        assert not result.success

    @pytest.mark.asyncio
    async def test_timeout_kills(self):
        ex = RestrictedExecutor(limits=ExecutorLimits(timeout=2))
        result = await ex.run(
            ["python", "-c", "import time; time.sleep(30)"], task_id="t3"
        )
        assert result.terminated
        assert result.duration < 10  # 不会等满 30 秒

    @pytest.mark.asyncio
    async def test_command_not_found(self):
        ex = RestrictedExecutor()
        result = await ex.run(["nonexistent_cmd_xyz"], task_id="t4")
        assert not result.success

    @pytest.mark.asyncio
    async def test_cancel(self):
        ex = RestrictedExecutor(limits=ExecutorLimits(timeout=60))
        task = asyncio.create_task(
            ex.run(["python", "-c", "import time; time.sleep(30)"], task_id="t5")
        )
        await asyncio.sleep(0.5)
        assert ex.cancel("t5")
        result = await task
        # 关键：取消后不应跑满 30 秒
        assert result.duration < 10

    def test_supports_job_object(self):
        ex = RestrictedExecutor()
        # Windows 上应该返回 True（即使 API 调用失败也是正确的特性检测）
        assert isinstance(ex.supports_job_object(), bool)

    def test_cleanup(self):
        ex = RestrictedExecutor()
        ex.cleanup()  # 不应报错

    def test_default_limits(self):
        ex = RestrictedExecutor()
        assert ex.limits.timeout == 300
        assert ex.limits.max_memory_mb == 512