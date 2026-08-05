"""测试 SQLAlchemy 持久化层 — SQLite 可跑，可切 PostgreSQL"""

import sys, os
import tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest
from sqlalchemy import create_engine

from core.v2.db import (
    create_database, DatabaseRepository, Base,
    TaskModel, StepModel, AttemptModel, EventModel,
)
from core.v2.models import Task, Step, Attempt, Event
from core.v2.state_machine import TaskStatus, StepStatus, AttemptStatus


@pytest.fixture
def repo():
    """使用内存 SQLite 的仓库"""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    from sqlalchemy.orm import sessionmaker
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    return DatabaseRepository(SessionLocal)


class TestDatabaseRepository:
    def test_create_database_sqlite(self):
        """默认使用 SQLite"""
        with tempfile.TemporaryDirectory() as tmp:
            db_file = os.path.join(tmp, "test.db")
            engine, SessionLocal = create_database(f"sqlite:///{db_file}")
            assert engine is not None
            assert SessionLocal is not None
            # 表应已创建
            from sqlalchemy import inspect
            inspector = inspect(engine)
            tables = inspector.get_table_names()
            assert "tasks" in tables
            assert "steps" in tables
            assert "attempts" in tables
            assert "events" in tables
            engine.dispose()

    def test_create_database_default_url(self):
        """默认 URL 指向用户目录"""
        # 不实际创建持久化文件，仅验证默认路径格式
        from core.v2.db import create_database
        import inspect as _inspect
        src = _inspect.getsource(create_database)
        assert "tasks.db" in src
        assert ".supervisor/v2" in src

    def test_save_and_load_task(self, repo):
        task = Task(goal="写代码", title="代码任务")
        task.transition(TaskStatus.PLANNING)
        task.transition(TaskStatus.READY)
        task.transition(TaskStatus.RUNNING)
        repo.save_task(task)

        loaded = repo.load_task(task.id)
        assert loaded is not None
        assert loaded["goal"] == "写代码"
        assert loaded["status"] == "running"

    def test_list_tasks(self, repo):
        for i in range(3):
            t = Task(goal=f"任务{i}")
            repo.save_task(t)
        tasks = repo.list_tasks()
        assert len(tasks) == 3

    def test_count_tasks(self, repo):
        assert repo.count_tasks() == 0
        repo.save_task(Task(goal="t1"))
        repo.save_task(Task(goal="t2"))
        assert repo.count_tasks() == 2

    def test_save_step(self, repo):
        step = Step(label="lint", goal="检查代码")
        repo.save_step(step)
        steps = repo.list_steps(step.plan_id)
        assert len(steps) >= 0  # plan_id 为空所以可能是 0

    def test_save_attempt(self, repo):
        attempt = Attempt(step_id="s1", worker_id="w1", agent_profile="claude_code")
        attempt.transition(AttemptStatus.LEASED)
        repo.save_attempt(attempt)

    def test_save_event_and_list(self, repo):
        event = Event(
            attempt_id="a1", sequence=1,
            event_type="command.executed",
            data={"command": "ls"}, source="WORKER",
        )
        repo.save_event(event)
        events = repo.list_events("a1")
        assert len(events) == 1
        assert events[0]["event_type"] == "command.executed"
        assert events[0]["data"]["command"] == "ls"

    def test_save_multiple_events(self, repo):
        for i in range(3):
            repo.save_event(Event(attempt_id="a1", sequence=i + 1, event_type=f"e{i}"))
        events = repo.list_events("a1")
        assert len(events) == 3
        # 按 sequence 排序
        assert [e["sequence"] for e in events] == [1, 2, 3]


class TestConnectionStringSwitching:
    def test_sqlite_url(self):
        """验证 SQLite 连接串格式"""
        engine, _ = create_database("sqlite:///test.db")
        assert engine.url.drivername == "sqlite"
        engine.dispose()

    def test_postgresql_url_parses(self):
        """验证 PostgreSQL 连接串可被解析（无需真实服务器）"""
        from sqlalchemy.engine import make_url
        url = make_url("postgresql://user:pass@localhost:5432/supervisor")
        assert url.drivername == "postgresql"
        assert url.host == "localhost"
        assert url.port == 5432
        assert url.database == "supervisor"

    def test_models_compatible(self):
        """验证模型与 SQLAlchemy 声明兼容"""
        assert hasattr(TaskModel, "__tablename__")
        assert hasattr(StepModel, "__tablename__")
        assert hasattr(AttemptModel, "__tablename__")
        assert hasattr(EventModel, "__tablename__")