"""SQLAlchemy 持久化层 — SQLite 可跑，切换 PostgreSQL 只需改连接字符串

连接字符串：
  SQLite:    sqlite:///C:/Users/k/.supervisor/v2/tasks.db
  PostgreSQL: postgresql://user:password@host:5432/dbname

切换后端时无需改代码，只需改 DATABASE_URL。
"""

from __future__ import annotations

import os
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, String, Text, Integer, Float, DateTime
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker


class Base(DeclarativeBase):
    pass


class TaskModel(Base):
    """Task 持久化模型"""
    __tablename__ = "tasks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    goal: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(32), default="draft")
    plan_id: Mapped[str] = mapped_column(String(64), default="")
    constraints: Mapped[str] = mapped_column(Text, default="{}")
    metadata_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class StepModel(Base):
    """Step 持久化模型"""
    __tablename__ = "steps"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    plan_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    label: Mapped[str] = mapped_column(String(100), default="")
    goal: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(32), default="queued")
    depends_on: Mapped[str] = mapped_column(Text, default="[]")
    attempt_sequence: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class AttemptModel(Base):
    """Attempt 持久化模型"""
    __tablename__ = "attempts"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    step_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    sequence: Mapped[int] = mapped_column(Integer, default=1)
    worker_id: Mapped[str] = mapped_column(String(64), default="")
    agent_profile: Mapped[str] = mapped_column(String(100), default="")
    status: Mapped[str] = mapped_column(String(32), default="pending")
    duration: Mapped[float] = mapped_column(Float, default=0.0)
    error: Mapped[str] = mapped_column(Text, default="")
    error_category: Mapped[str] = mapped_column(String(50), default="")
    fencing_token: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class EventModel(Base):
    """Event 持久化模型"""
    __tablename__ = "events"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    attempt_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    sequence: Mapped[int] = mapped_column(Integer, default=1)
    event_type: Mapped[str] = mapped_column(String(50), default="")
    data: Mapped[str] = mapped_column(Text, default="{}")
    source: Mapped[str] = mapped_column(String(20), default="")
    timestamp: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


def create_database(
    url: str | None = None,
    echo: bool = False,
) -> tuple:
    """创建数据库引擎和会话工厂

    Args:
        url: SQLAlchemy 连接字符串
             默认: sqlite:///~/.supervisor/v2/tasks.db
        echo: 是否打印 SQL

    Returns:
        (engine, SessionLocal)
    """
    if not url:
        db_path = os.path.expanduser("~/.supervisor/v2/tasks.db")
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        url = f"sqlite:///{db_path}"

    # SQLite 需要 check_same_thread=False (多线程访问)
    kwargs = {}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}

    engine = create_engine(url, echo=echo, **kwargs)
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    return engine, SessionLocal


class DatabaseRepository:
    """基于 SQLAlchemy 的 v2 数据仓库

    用法:
        engine, SessionLocal = create_database("sqlite:///tasks.db")
        repo = DatabaseRepository(SessionLocal)
    """

    def __init__(self, session_factory):
        self._session_factory = session_factory

    # ── Task ──────────────────────────────────────

    def save_task(self, task) -> None:
        """保存 Task（v2 领域模型对象）"""
        with self._session_factory() as session:
            model = session.get(TaskModel, task.id)
            if model is None:
                model = TaskModel(id=task.id)
                session.add(model)
            model.title = task.title
            model.goal = task.goal
            model.status = task.status.value if hasattr(task.status, 'value') else str(task.status)
            model.plan_id = task.plan_id or ""
            model.constraints = json.dumps(task.constraints, ensure_ascii=False)
            model.metadata_json = json.dumps(task.metadata, ensure_ascii=False)
            model.updated_at = datetime.now()
            session.commit()

    def load_task(self, task_id: str) -> dict | None:
        """加载 Task，返回 dict"""
        with self._session_factory() as session:
            model = session.get(TaskModel, task_id)
            if model is None:
                return None
            return {
                "id": model.id,
                "title": model.title,
                "goal": model.goal,
                "status": model.status,
                "plan_id": model.plan_id,
                "created_at": model.created_at.isoformat() if model.created_at else "",
            }

    def list_tasks(self, limit: int = 50) -> list[dict]:
        """列出最近 Task"""
        with self._session_factory() as session:
            models = session.query(TaskModel).order_by(
                TaskModel.created_at.desc()
            ).limit(limit).all()
            return [
                {
                    "id": m.id, "title": m.title, "goal": m.goal,
                    "status": m.status,
                    "created_at": m.created_at.isoformat() if m.created_at else "",
                }
                for m in models
            ]

    def count_tasks(self) -> int:
        with self._session_factory() as session:
            return session.query(TaskModel).count()

    # ── Step ──────────────────────────────────────

    def save_step(self, step) -> None:
        """保存 Step"""
        with self._session_factory() as session:
            model = session.get(StepModel, step.id)
            if model is None:
                model = StepModel(id=step.id)
                session.add(model)
            model.plan_id = step.plan_id
            model.label = step.label
            model.goal = step.goal
            model.status = step.status.value if hasattr(step.status, 'value') else str(step.status)
            model.depends_on = json.dumps(step.depends_on)
            model.attempt_sequence = step.attempt_sequence
            session.commit()

    def list_steps(self, plan_id: str) -> list[dict]:
        with self._session_factory() as session:
            models = session.query(StepModel).filter(
                StepModel.plan_id == plan_id
            ).all()
            return [
                {"id": m.id, "label": m.label, "goal": m.goal, "status": m.status}
                for m in models
            ]

    # ── Attempt ───────────────────────────────────

    def save_attempt(self, attempt) -> None:
        with self._session_factory() as session:
            model = session.get(AttemptModel, attempt.id)
            if model is None:
                model = AttemptModel(id=attempt.id)
                session.add(model)
            model.step_id = attempt.step_id
            model.sequence = attempt.sequence
            model.worker_id = attempt.worker_id
            model.agent_profile = attempt.agent_profile
            model.status = attempt.status.value if hasattr(attempt.status, 'value') else str(attempt.status)
            model.duration = attempt.duration
            model.error = attempt.error
            model.error_category = attempt.error_category
            model.fencing_token = attempt.fencing_token
            session.commit()

    # ── Event ─────────────────────────────────────

    def save_event(self, event) -> None:
        with self._session_factory() as session:
            model = EventModel(
                id=event.id,
                attempt_id=event.attempt_id,
                sequence=event.sequence,
                event_type=event.event_type,
                data=json.dumps(event.data, ensure_ascii=False),
                source=event.source,
                timestamp=datetime.now(),
            )
            session.add(model)
            session.commit()

    def list_events(self, attempt_id: str, limit: int = 100) -> list[dict]:
        with self._session_factory() as session:
            models = session.query(EventModel).filter(
                EventModel.attempt_id == attempt_id
            ).order_by(EventModel.sequence).limit(limit).all()
            return [
                {
                    "sequence": m.sequence,
                    "event_type": m.event_type,
                    "data": json.loads(m.data or "{}"),
                    "source": m.source,
                }
                for m in models
            ]