"""测试 ProcessWrapper"""

import asyncio
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest
from worker.process_wrapper import ProcessWrapper, ProcessEvent


class TestProcessWrapper:
    @pytest.mark.asyncio
    async def test_run_simple_command(self):
        w = ProcessWrapper()
        result = await w.run(["python", "-c", "print('hello')"], task_id="test1")
        assert result.returncode == 0
        assert "hello" in result.stdout
        assert not result.cancelled
        assert result.duration > 0

    @pytest.mark.asyncio
    async def test_events_are_captured(self):
        w = ProcessWrapper()
        result = await w.run(["python", "-c", "print('hello')"], task_id="test2")
        event_types = [e.event_type for e in result.events]
        assert "attempt.started" in event_types
        assert "log.output" in event_types
        assert "attempt.completed" in event_types

    @pytest.mark.asyncio
    async def test_event_sequence_increments(self):
        w = ProcessWrapper()
        result = await w.run(["python", "-c", "print('hello')"], task_id="test3")
        sequences = [e.sequence for e in result.events]
        assert sequences == sorted(sequences)  # 严格递增
        assert len(set(sequences)) == len(sequences)  # 无重复

    @pytest.mark.asyncio
    async def test_failed_command(self):
        w = ProcessWrapper()
        result = await w.run(["python", "-c", "import nonexistent_module"], task_id="test4")
        assert result.returncode != 0
        event_types = [e.event_type for e in result.events]
        assert "attempt.failed" in event_types

    @pytest.mark.asyncio
    async def test_command_not_found(self):
        w = ProcessWrapper()
        result = await w.run(["nonexistent_command_xyz"], task_id="test5")
        assert result.returncode == -1
        assert "不存在" in result.stderr or "not found" in result.stderr.lower()

    @pytest.mark.asyncio
    async def test_timeout(self):
        w = ProcessWrapper()
        result = await w.run(
            ["python", "-c", "import time; time.sleep(10)"],
            task_id="test6",
            timeout=2,
        )
        assert result.cancelled or result.returncode != 0
        event_types = [e.event_type for e in result.events]
        # 超时可能触发 timeout.reached 或 attempt.cancelled
        assert any("timeout" in et or "cancelled" in et for et in event_types)

    @pytest.mark.asyncio
    async def test_cancel(self):
        w = ProcessWrapper()
        # 启动一个长时间运行的进程
        task = asyncio.create_task(
            w.run(["python", "-c", "import time; time.sleep(30)"], task_id="test7", timeout=60)
        )
        await asyncio.sleep(0.5)  # 确保进程已启动
        cancelled = await w.cancel("test7")
        result = await task
        # 取消后进程应已终止，result 可能标记为 cancelled 或 failed
        assert cancelled or result.returncode != 0
        assert result.duration < 10  # 不应该跑完 30 秒

    @pytest.mark.asyncio
    async def test_cancel_nonexistent(self):
        w = ProcessWrapper()
        cancelled = await w.cancel("nonexistent")
        assert not cancelled

    @pytest.mark.asyncio
    async def test_stdout_content_in_event(self):
        w = ProcessWrapper()
        result = await w.run(["python", "-c", "print('A' * 1000)"], task_id="test8")
        # 验证 stdout 内容完整
        assert len(result.stdout) >= 1000

    @pytest.mark.asyncio
    async def test_event_source(self):
        w = ProcessWrapper()
        result = await w.run(["python", "-c", "print('hi')"], task_id="test9")
        for e in result.events:
            assert e.source == "WORKER"


class TestProcessEvent:
    def test_event_fields(self):
        e = ProcessEvent(sequence=1, event_type="test", data={"key": "val"}, timestamp=1000.0)
        assert e.sequence == 1
        assert e.event_type == "test"
        assert e.data["key"] == "val"
        assert e.source == "WORKER"


class TestProcessGroupSafety:
    """回归：cancel 不能误杀父进程/runner（曾用 killpg 杀掉整个进程组）"""

    @pytest.mark.asyncio
    async def test_cancel_does_not_kill_parent(self):
        """cancel 不应误杀父进程（关键回归）"""
        if os.name == "nt":
            pytest.skip("仅 POSIX 验证进程组")
        import os as _os
        w = ProcessWrapper()
        # 启动一个 sleep 子进程
        task = asyncio.create_task(
            w.run(["python", "-c", "import time; time.sleep(30)"], task_id="grp-cancel")
        )
        await asyncio.sleep(0.5)
        parent_pid = _os.getpid()
        # cancel 应只杀子进程，父进程（pytest runner）必须存活
        await w.cancel("grp-cancel")
        await task
        # 父进程仍存活 = killpg 没有误杀进程组
        assert _os.getpid() == parent_pid