"""测试任务状态机"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from datetime import datetime
from core.task import Task, TaskStatus


class TestTaskCreation:
    def test_create_task(self):
        task = Task(prompt="写一个脚本")
        assert task.prompt == "写一个脚本"
        assert task.status == TaskStatus.PENDING
        assert task.id is not None
        assert len(task.id) > 0  # 有 ID 即可

    def test_task_with_description(self):
        task = Task(prompt="test", description="测试任务")
        assert task.description == "测试任务"

    def test_task_with_metadata(self):
        task = Task(prompt="test", metadata={"force_agent": "codex"})
        assert task.metadata["force_agent"] == "codex"


class TestTaskStateMachine:
    def test_pending_to_assigned(self):
        task = Task(prompt="test")
        task.transition(TaskStatus.ASSIGNED)
        assert task.status == TaskStatus.ASSIGNED

    def test_full_lifecycle(self):
        task = Task(prompt="test")
        task.transition(TaskStatus.ASSIGNED)
        task.transition(TaskStatus.RUNNING)
        task.transition(TaskStatus.REVIEWING)
        task.transition(TaskStatus.APPROVED)
        task.transition(TaskStatus.COMPLETED)
        assert task.status == TaskStatus.COMPLETED

    def test_invalid_transition_raises(self):
        task = Task(prompt="test")
        with pytest.raises(ValueError, match="非法状态转换"):
            task.transition(TaskStatus.COMPLETED)  # 不能直接从 PENDING 到 COMPLETED

    def test_cancel_from_running(self):
        task = Task(prompt="test")
        task.transition(TaskStatus.ASSIGNED)
        task.transition(TaskStatus.RUNNING)
        task.transition(TaskStatus.CANCELLED)
        assert task.status == TaskStatus.CANCELLED

    def test_cancel_from_reviewing(self):
        task = Task(prompt="test")
        task.transition(TaskStatus.ASSIGNED)
        task.transition(TaskStatus.RUNNING)
        task.transition(TaskStatus.REVIEWING)
        task.transition(TaskStatus.CANCELLED)
        assert task.status == TaskStatus.CANCELLED

    def test_cancel_from_awaiting_user(self):
        task = Task(prompt="test")
        task.transition(TaskStatus.ASSIGNED)
        task.transition(TaskStatus.RUNNING)
        task.transition(TaskStatus.REVIEWING)
        task.transition(TaskStatus.AWAITING_USER)
        task.transition(TaskStatus.CANCELLED)
        assert task.status == TaskStatus.CANCELLED

    def test_failure_and_diagnosis(self):
        task = Task(prompt="test")
        task.transition(TaskStatus.ASSIGNED)
        task.transition(TaskStatus.RUNNING)
        task.transition(TaskStatus.REVIEWING)
        task.transition(TaskStatus.FAILED)
        task.transition(TaskStatus.DIAGNOSING)
        task.transition(TaskStatus.RETRYING)
        assert task.status == TaskStatus.RETRYING

    def test_multiple_retries(self):
        task = Task(prompt="test")
        for _ in range(3):
            task.transition(TaskStatus.ASSIGNED)
            task.transition(TaskStatus.RUNNING)
            task.transition(TaskStatus.FAILED)
            task.transition(TaskStatus.DIAGNOSING)
            task.transition(TaskStatus.RETRYING)
        assert task.retry_count == 0  # 不会自动递增，由外部控制


class TestTaskProperties:
    def test_timestamps(self):
        task = Task(prompt="test")
        assert isinstance(task.created_at, datetime)
        assert isinstance(task.updated_at, datetime)

    def test_to_dict(self):
        task = Task(prompt="test", description="测试")
        task.transition(TaskStatus.ASSIGNED)
        task.agent = "codex"
        d = task.to_dict()
        assert d["prompt"] == "test"
        assert d["description"] == "测试"
        assert d["agent"] == "codex"
        assert d["status"] == "assigned"
        assert "id" in d

    def test_str_representation(self):
        task = Task(prompt="hello world")
        s = str(task)
        assert task.id in s
        assert "pending" in s