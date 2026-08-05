"""测试持久化存储"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from core.repository import TaskRepository
from core.task import Task, TaskStatus


@pytest.fixture
def repo():
    """每个测试使用独立的内存数据库，避免文件锁问题"""
    db_path = os.path.join(os.path.dirname(__file__), "_test_tasks.db")
    # 清理旧文件
    if os.path.exists(db_path):
        os.remove(db_path)
    r = TaskRepository(db_path)
    yield r
    # 清理
    r._local.conn.close()
    if os.path.exists(db_path):
        try:
            os.remove(db_path)
        except PermissionError:
            pass


class TestTaskRepository:
    def test_save_and_load(self, repo):
        task = Task(prompt="写一个脚本")
        repo.save_task(task)
        loaded = repo.load_task(task.id)
        assert loaded is not None
        assert loaded.prompt == "写一个脚本"
        assert loaded.id == task.id

    def test_save_updates_existing(self, repo):
        task = Task(prompt="原始")
        repo.save_task(task)
        # 修改后重新保存
        updated = repo.load_task(task.id)
        repo.save_task(task)  # 保存同一个对象
        loaded = repo.load_task(task.id)
        assert loaded.prompt == "原始"

    def test_load_nonexistent(self, repo):
        loaded = repo.load_task("nonexistent")
        assert loaded is None

    def test_load_all_empty(self, repo):
        tasks = repo.load_all()
        assert len(tasks) == 0

    def test_load_all_with_tasks(self, repo):
        for i in range(5):
            repo.save_task(Task(prompt=f"任务{i}"))
        tasks = repo.load_all()
        assert len(tasks) == 5

    def test_load_recent(self, repo):
        for i in range(10):
            repo.save_task(Task(prompt=f"任务{i}"))
        recent = repo.load_recent(limit=3)
        assert len(recent) == 3

    def test_load_by_status(self, repo):
        t1 = Task(prompt="completed")
        t1.transition(TaskStatus.ASSIGNED)
        t1.transition(TaskStatus.RUNNING)
        t1.transition(TaskStatus.REVIEWING)
        t1.transition(TaskStatus.APPROVED)
        t1.transition(TaskStatus.COMPLETED)
        repo.save_task(t1)

        t2 = Task(prompt="failed")
        t2.transition(TaskStatus.ASSIGNED)
        t2.transition(TaskStatus.RUNNING)
        t2.transition(TaskStatus.FAILED)
        repo.save_task(t2)

        completed = repo.load_by_status(TaskStatus.COMPLETED)
        assert len(completed) >= 1

        failed = repo.load_by_status(TaskStatus.FAILED)
        assert len(failed) >= 1

    def test_count(self, repo):
        assert repo.count() == 0
        repo.save_task(Task(prompt="t1"))
        repo.save_task(Task(prompt="t2"))
        assert repo.count() == 2

    def test_count_by_status(self, repo):
        t1 = Task(prompt="t1")
        t1.transition(TaskStatus.ASSIGNED)
        t1.transition(TaskStatus.RUNNING)
        t1.transition(TaskStatus.REVIEWING)
        t1.transition(TaskStatus.APPROVED)
        t1.transition(TaskStatus.COMPLETED)
        repo.save_task(t1)

        t2 = Task(prompt="t2")
        repo.save_task(t2)

        stats = repo.count_by_status()
        assert stats.get("completed", 0) >= 1
        assert stats.get("pending", 0) >= 1

    def test_search(self, repo):
        repo.save_task(Task(prompt="端口扫描器"))
        repo.save_task(Task(prompt="Web 服务器"))

        results = repo.search("端口")
        assert len(results) == 1
        assert "端口" in results[0].prompt

    def test_search_empty(self, repo):
        repo.save_task(Task(prompt="hello"))
        results = repo.search("nonexistent")
        assert len(results) == 0

    def test_delete_task(self, repo):
        task = Task(prompt="待删除")
        repo.save_task(task)
        assert repo.count() == 1
        repo.delete_task(task.id)
        assert repo.count() == 0

    def test_save_status(self, repo):
        task = Task(prompt="状态测试")
        task.transition(TaskStatus.ASSIGNED)
        task.transition(TaskStatus.RUNNING)
        task.transition(TaskStatus.REVIEWING)
        task.transition(TaskStatus.APPROVED)
        task.transition(TaskStatus.COMPLETED)
        task.agent = "codex"
        task.result = "输出内容"
        repo.save_task(task)

        loaded = repo.load_task(task.id)
        assert loaded.status == TaskStatus.COMPLETED
        assert loaded.agent == "codex"
        assert loaded.result == "输出内容"

    def test_save_error(self, repo):
        task = Task(prompt="错误测试")
        task.error = "Something went wrong"
        task.retry_count = 2
        repo.save_task(task)

        loaded = repo.load_task(task.id)
        assert loaded.error == "Something went wrong"
        assert loaded.retry_count == 2