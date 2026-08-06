"""测试 V2 历史查询"""

import sys, os, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest
from core.v2.runtime import V2Runtime
from core.v2.models import Task
from core.v2.state_machine import TaskStatus


@pytest.fixture
def runtime():
    with tempfile.TemporaryDirectory() as tmp:
        yield V2Runtime(v2_dir=tmp)


def _save_task(runtime, goal, status, updated_at=None):
    """保存一个带状态的 Task"""
    task = Task(goal=goal, title=goal[:20])
    # 直接设置状态（跳过状态机转换，测试用）
    task.status = status
    if updated_at:
        task.updated_at = updated_at
    runtime.save_state(task)
    return task


class TestSearchTasks:
    def test_empty(self, runtime):
        assert runtime.search_tasks() == []

    def test_all_tasks(self, runtime):
        _save_task(runtime, "写代码", TaskStatus.READY_FOR_REVIEW)
        _save_task(runtime, "修复 bug", TaskStatus.FAILED)
        tasks = runtime.search_tasks()
        assert len(tasks) == 2

    def test_filter_by_status(self, runtime):
        _save_task(runtime, "任务1", TaskStatus.FAILED)
        _save_task(runtime, "任务2", TaskStatus.READY_FOR_REVIEW)
        failed = runtime.search_tasks(status="failed")
        assert len(failed) == 1
        assert failed[0].goal == "任务1"

    def test_filter_by_query(self, runtime):
        _save_task(runtime, "写一个端口扫描器", TaskStatus.READY_FOR_REVIEW)
        _save_task(runtime, "写一个 Web 服务器", TaskStatus.READY_FOR_REVIEW)
        results = runtime.search_tasks(query="端口")
        assert len(results) == 1
        assert "端口" in results[0].goal

    def test_query_case_insensitive(self, runtime):
        _save_task(runtime, "Write Python Script", TaskStatus.READY_FOR_REVIEW)
        results = runtime.search_tasks(query="python")
        assert len(results) == 1

    def test_limit(self, runtime):
        for i in range(5):
            _save_task(runtime, f"任务{i}", TaskStatus.READY_FOR_REVIEW)
        results = runtime.search_tasks(limit=2)
        assert len(results) == 2

    def test_status_and_query_combined(self, runtime):
        _save_task(runtime, "写扫描器", TaskStatus.FAILED)
        _save_task(runtime, "写扫描器", TaskStatus.READY_FOR_REVIEW)
        results = runtime.search_tasks(query="扫描", status="failed")
        assert len(results) == 1
        assert results[0].status == TaskStatus.FAILED

    def test_sorted_by_updated_at(self, runtime):
        import datetime
        t1 = _save_task(runtime, "旧任务", TaskStatus.READY_FOR_REVIEW)
        t1.updated_at = datetime.datetime(2026, 1, 1)
        runtime.save_state(t1)
        t2 = _save_task(runtime, "新任务", TaskStatus.READY_FOR_REVIEW)
        t2.updated_at = datetime.datetime(2026, 6, 1)
        runtime.save_state(t2)

        results = runtime.search_tasks()
        assert results[0].goal == "新任务"  # 更新的在前

    def test_invalid_status_returns_empty(self, runtime):
        _save_task(runtime, "任务", TaskStatus.READY_FOR_REVIEW)
        results = runtime.search_tasks(status="nonexistent_status")
        assert len(results) == 0