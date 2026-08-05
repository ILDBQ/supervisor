"""测试 v2 数据隔离 — v2 与 legacy 互不干扰"""

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import json
import tempfile
from pathlib import Path

import pytest
from core.v2.runtime import V2Runtime
from core.v2.models import Task
from core.v2.state_machine import TaskStatus


class TestDataIsolation:
    def test_v2_uses_separate_directory(self):
        """v2 数据应存储在独立目录"""
        with tempfile.TemporaryDirectory() as tmp:
            runtime = V2Runtime(v2_dir=tmp)
            # 验证目录结构
            assert (Path(tmp) / "workspace").exists()
            assert (Path(tmp) / "logs").exists()
            assert (Path(tmp) / "data").exists()

    def test_v2_data_not_in_legacy_dir(self, mock_router):
        """v2 数据不应出现在 legacy 目录"""
        with tempfile.TemporaryDirectory() as tmp:
            v2_dir = os.path.join(tmp, "v2")
            runtime = V2Runtime(v2_dir=v2_dir, router=mock_router)
            # 运行一个任务
            import asyncio
            result = asyncio.run(runtime.run("test goal"))
            runtime.save_state(
                Task(id=result.task_id, goal="test goal", status=TaskStatus.READY_FOR_REVIEW)
            )
            # v2 数据在 v2 目录
            data_files = list(Path(v2_dir).rglob("*.json"))
            assert len(data_files) > 0
            # legacy 目录不应有 v2 数据
            legacy_dir = os.path.join(tmp, "legacy")
            assert not Path(legacy_dir).exists() or len(list(Path(legacy_dir).rglob("*.json"))) == 0

    def test_v2_task_not_in_legacy_repo(self, mock_router):
        """v2 Task 不应出现在 legacy 的 repository 中"""
        with tempfile.TemporaryDirectory() as tmp:
            v2_dir = os.path.join(tmp, "v2")
            runtime = V2Runtime(v2_dir=v2_dir, router=mock_router)

            import asyncio
            result = asyncio.run(runtime.run("test goal"))
            runtime.save_state(
                Task(id=result.task_id, goal="test goal", status=TaskStatus.READY_FOR_REVIEW)
            )

            # v2 能加载自己的 Task
            tasks = runtime.list_tasks()
            assert len(tasks) >= 1
            assert any(t.id == result.task_id for t in tasks)

            # legacy 的 repository 不应包含 v2 Task
            from core.repository import TaskRepository
            with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
                db_path = f.name
            try:
                repo = TaskRepository(db_path)
                legacy_tasks = repo.load_all()
                assert not any(t.id == result.task_id for t in legacy_tasks)
            finally:
                repo._local.conn.close()
                if os.path.exists(db_path):
                    os.unlink(db_path)


class TestV2Runtime:
    @pytest.mark.asyncio
    async def test_run_simple(self, mock_router):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = V2Runtime(v2_dir=tmp, router=mock_router)
            result = await runtime.run("写一个 Python 函数", timeout=30)
            assert result.task_id is not None
            assert result.plan_id is not None
            assert result.status in ("ready_for_review", "failed")
            assert len(result.steps) > 0

    @pytest.mark.asyncio
    async def test_run_creates_events(self, mock_router):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = V2Runtime(v2_dir=tmp, router=mock_router)
            result = await runtime.run("hello world", timeout=30)
            assert len(result.events) > 0
            # 应包含开始事件
            event_types = {e["event_type"] for e in result.events}
            assert "attempt.started" in event_types

    @pytest.mark.asyncio
    async def test_run_with_custom_id(self, mock_router):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = V2Runtime(v2_dir=tmp, router=mock_router)
            result = await runtime.run("test", task_id="custom-id-123", timeout=30)
            assert result.task_id == "custom-id-123"

    @pytest.mark.asyncio
    async def test_run_uses_router(self, mock_router):
        """验证 runtime 通过 Agent Router 执行"""
        with tempfile.TemporaryDirectory() as tmp:
            runtime = V2Runtime(v2_dir=tmp, router=mock_router)
            result = await runtime.run("写一个 Python 函数", timeout=30)
            # 验证 router 确实被调用了
            assert len(mock_router.executed_goals) >= 1
            # 验证结果是 ready_for_review (mock 成功)
            assert result.status == "ready_for_review"

    def test_save_and_load_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = V2Runtime(v2_dir=tmp)
            task = Task(goal="持久化测试")
            task.transition(TaskStatus.PLANNING)
            task.transition(TaskStatus.READY)
            task.transition(TaskStatus.RUNNING)
            task.transition(TaskStatus.VERIFYING)
            task.transition(TaskStatus.READY_FOR_REVIEW)
            runtime.save_state(task)

            loaded = runtime.load_task(task.id)
            assert loaded is not None
            assert loaded.goal == "持久化测试"
            assert loaded.status == TaskStatus.READY_FOR_REVIEW

    def test_list_tasks(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = V2Runtime(v2_dir=tmp)
            # 保存多个 Task
            for i in range(3):
                task = Task(goal=f"任务{i}")
                runtime.save_state(task)
            tasks = runtime.list_tasks()
            assert len(tasks) == 3


class TestLegacyCompat:
    """验证旧代码不受 v2 影响"""

    def test_legacy_repo_unaffected(self, tmp_path, mock_router):
        """legacy 的 repository 在 v2 运行后仍正常工作"""
        # 先运行 v2
        with tempfile.TemporaryDirectory() as v2_tmp:
            runtime = V2Runtime(v2_dir=v2_tmp, router=mock_router)
            import asyncio
            result = asyncio.run(runtime.run("v2 task"))

        # legacy repository 不受影响
        from core.repository import TaskRepository
        db_path = tmp_path / "legacy_tasks.db"
        repo = TaskRepository(str(db_path))
        # 保存一个 legacy task
        from core.task import Task as LegacyTask
        t = LegacyTask(prompt="legacy task")
        repo.save_task(t)
        loaded = repo.load_task(t.id)
        assert loaded is not None
        assert loaded.prompt == "legacy task"
        # v2 task 不应出现在 legacy 中
        assert repo.load_task(result.task_id) is None
        repo._local.conn.close()