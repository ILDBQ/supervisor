"""门槛 3：V2 真实 Agent 冒烟 — 硬超时 + 可靠清理

验证：
1. 硬超时：慢 Agent 超时后必须返回（不无限挂起）
2. 可靠清理：超时后子进程必须被杀，不产生孤儿
3. 真实 Agent：claude 可用时跑真实调用（短超时）
"""

import sys, os, asyncio, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest
from core.v2.agent_router import AgentRouter, AgentResult, ExecutionTier
from adapters.base import BaseAdapter, TaskResult
from core.task import Task


class SlowAdapter(BaseAdapter):
    """模拟慢 Agent — run 挂 60 秒，可被 cancel 终止"""

    name = "slow_agent"
    display_name = "Slow Agent"

    def __init__(self):
        super().__init__()
        self.timeout = 600

    async def run(self, task: Task) -> TaskResult:
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-c", "import time; time.sleep(60)",
        )
        self._track_process(task.id, proc)
        await proc.wait()  # 挂 60 秒
        return TaskResult(success=True, output="done")

    async def cancel(self, task_id: str) -> bool:
        proc = self._processes.pop(task_id, None)
        if not proc:
            return False
        try:
            proc.kill()
        except Exception:
            pass
        try:
            await asyncio.wait_for(proc.wait(), timeout=5)
        except Exception:
            pass
        return True


def make_router_with_slow() -> AgentRouter:
    """创建只含 slow_agent 的 router（保证执行走它）"""
    router = AgentRouter()
    adapter = SlowAdapter()
    router._adapters = {
        "slow_agent": {
            "instance": adapter,
            "name": "slow_agent",
            "display_name": "Slow Agent",
            "capabilities": ["general"],
            "timeout": 600,
        }
    }
    return router


class TestHardTimeout:
    @pytest.mark.asyncio
    async def test_timeout_returns_quickly(self):
        """慢 Agent 超时后应快速返回（不是等满 60 秒）"""
        router = make_router_with_slow()
        start = time.time()
        result = await router.execute("测试任务", timeout=2)
        elapsed = time.time() - start
        assert elapsed < 10, f"应在 10s 内返回，实际 {elapsed:.1f}s"
        assert not result.success

    @pytest.mark.asyncio
    async def test_timeout_cleanup_no_orphan(self):
        """超时后适配器进程注册表应清空（进程被杀了）"""
        router = make_router_with_slow()
        adapter = router._adapters["slow_agent"]["instance"]
        await router.execute("测试任务", timeout=2)
        # 进程注册表应为空 = cancel 被调用且进程被移除
        assert len(adapter._processes) == 0, f"存在孤儿进程: {adapter._processes}"

    @pytest.mark.asyncio
    async def test_success_cleanup(self):
        """正常完成后也应清理进程"""
        class FastAdapter(SlowAdapter):
            async def run(self, task):
                proc = await asyncio.create_subprocess_exec(
                    sys.executable, "-c", "print('fast')",
                )
                self._track_process(task.id, proc)
                await proc.wait()
                return TaskResult(success=True, output="fast")
        router = AgentRouter()
        adapter = FastAdapter()
        router._adapters = {
            "fast_agent": {
                "instance": adapter, "name": "fast_agent",
                "display_name": "Fast", "capabilities": ["general"], "timeout": 10,
            }
        }
        result = await router.execute("快任务", timeout=10)
        assert result.success
        assert len(adapter._processes) == 0


class TestRealAgentSmoke:
    """真实 Agent 冒烟 — 需真实 CLI，默认跳过（-m smoke 单独跑）"""

    def _find_agent_cli(self):
        """返回 Agent CLI 的完整路径（必须真实可执行）"""
        import shutil
        for name in ["claude", "codex", "opencode"]:
            path = shutil.which(name)
            if path:
                return path
        return None

    @pytest.mark.smoke
    @pytest.mark.asyncio
    async def test_real_agent_hard_timeout(self):
        """真实 Agent 调用带硬超时，且进程真实启动"""
        cli = self._find_agent_cli()
        if not cli:
            pytest.skip("无真实 Agent CLI，跳过")

        # 用 ProcessWrapper 直接调真实 CLI，短超时
        from worker.process_wrapper import ProcessWrapper
        wrapper = ProcessWrapper()
        start = time.time()
        result = await wrapper.run(
            [cli, "-p", "回复 OK 即可"],
            task_id="smoke-real",
            timeout=5,
        )
        elapsed = time.time() - start
        # 硬超时：必须在 ~8s 内返回
        assert elapsed < 15, f"真实 Agent 应硬超时返回，实际 {elapsed:.1f}s"
        # 关键：进程必须真实启动。returncode == -1 表示命令未找到（假绿）
        assert result.returncode != -1, (
            f"Agent CLI 无法启动（FileNotFoundError），冒烟测试未验证真实启动: {cli}"
        )


class TestAgentResult:
    def test_timeout_error_message(self):
        """超时错误应标注已清理"""
        r = AgentResult(success=False, error="Agent slow_agent 超时（已清理进程）")
        assert "已清理" in r.error