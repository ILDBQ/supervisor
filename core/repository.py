"""TaskRepository — SQLite 持久化存储层"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from core.task import Task, TaskStatus


class TaskRepository:
    """任务持久化存储 — SQLite 后端"""

    def __init__(self, db_path: str | None = None):
        self._db_path = db_path or self._default_path()
        self._local = threading.local()
        self._init_db()

    @staticmethod
    def _default_path() -> str:
        return str(Path.home() / ".supervisor" / "tasks.db")

    # ── 数据库连接管理 ──────────────────────────────

    @property
    def _conn(self) -> sqlite3.Connection:
        """获取线程本地连接"""
        if not hasattr(self._local, "conn") or self._local.conn is None:
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
            self._local.conn = sqlite3.connect(self._db_path)
            self._local.conn.row_factory = sqlite3.Row
            self._local.conn.execute("PRAGMA journal_mode=WAL")
            self._local.conn.execute("PRAGMA busy_timeout=5000")
        return self._local.conn

    def _init_db(self) -> None:
        """初始化数据库表结构"""
        conn = self._conn
        conn.execute("""
            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY,
                prompt TEXT NOT NULL,
                description TEXT DEFAULT '',
                status TEXT NOT NULL,
                agent TEXT,
                result TEXT,
                error TEXT,
                retry_count INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                metadata TEXT DEFAULT '{}'
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_tasks_status
            ON tasks(status)
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_tasks_created
            ON tasks(created_at DESC)
        """)
        conn.commit()

    # ── 写操作 ──────────────────────────────────────

    def save_task(self, task: Task) -> None:
        """保存或更新任务"""
        conn = self._conn
        conn.execute("""
            INSERT INTO tasks (id, prompt, description, status, agent,
                               result, error, retry_count,
                               created_at, updated_at, metadata)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                status = excluded.status,
                agent = excluded.agent,
                result = excluded.result,
                error = excluded.error,
                retry_count = excluded.retry_count,
                updated_at = excluded.updated_at,
                metadata = excluded.metadata
        """, (
            task.id,
            task.prompt,
            task.description,
            str(task.status),
            task.agent,
            task.result,
            task.error,
            task.retry_count,
            task.created_at.isoformat(),
            task.updated_at.isoformat(),
            json.dumps(task.metadata, ensure_ascii=False),
        ))
        conn.commit()

    # ── 读操作 ──────────────────────────────────────

    def load_task(self, task_id: str) -> Task | None:
        """按 ID 加载单个任务"""
        conn = self._conn
        row = conn.execute(
            "SELECT * FROM tasks WHERE id = ?", (task_id,)
        ).fetchone()
        return self._row_to_task(row) if row else None

    def load_all(
        self,
        limit: int = 100,
        offset: int = 0,
    ) -> list[Task]:
        """加载所有任务（按创建时间倒序）"""
        conn = self._conn
        rows = conn.execute(
            "SELECT * FROM tasks ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (limit, offset),
        ).fetchall()
        return [self._row_to_task(r) for r in rows]

    def load_by_status(
        self,
        status: TaskStatus,
        limit: int = 100,
    ) -> list[Task]:
        """按状态加载任务"""
        conn = self._conn
        rows = conn.execute(
            "SELECT * FROM tasks WHERE status = ? ORDER BY created_at DESC LIMIT ?",
            (str(status), limit),
        ).fetchall()
        return [self._row_to_task(r) for r in rows]

    def load_recent(self, limit: int = 20) -> list[Task]:
        """加载最近 N 个任务"""
        return self.load_all(limit=limit)

    def count(self, status: TaskStatus | None = None) -> int:
        """统计任务数量"""
        conn = self._conn
        if status:
            row = conn.execute(
                "SELECT COUNT(*) as cnt FROM tasks WHERE status = ?",
                (str(status),),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT COUNT(*) as cnt FROM tasks"
            ).fetchone()
        return row["cnt"] if row else 0

    def count_by_status(self) -> dict[str, int]:
        """按状态统计任务数量"""
        conn = self._conn
        rows = conn.execute(
            "SELECT status, COUNT(*) as cnt FROM tasks GROUP BY status"
        ).fetchall()
        return {row["status"]: row["cnt"] for row in rows}

    def search(self, query: str, limit: int = 20) -> list[Task]:
        """搜索任务（按 prompt 模糊匹配）"""
        conn = self._conn
        rows = conn.execute(
            "SELECT * FROM tasks WHERE prompt LIKE ? ORDER BY created_at DESC LIMIT ?",
            (f"%{query}%", limit),
        ).fetchall()
        return [self._row_to_task(r) for r in rows]

    # ── 删除操作 ────────────────────────────────────

    def delete_task(self, task_id: str) -> None:
        """删除任务"""
        conn = self._conn
        conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        conn.commit()

    def clear_old(self, days: int = 30) -> int:
        """清理旧任务（超过指定天数的）"""
        conn = self._conn
        cursor = conn.execute(
            "DELETE FROM tasks WHERE created_at < datetime('now', ?)",
            (f"-{days} days",),
        )
        conn.commit()
        return cursor.rowcount

    # ── 工具方法 ────────────────────────────────────

    @staticmethod
    def _row_to_task(row: sqlite3.Row) -> Task:
        """将 SQLite 行转换为 Task 对象"""
        task = Task(
            prompt=row["prompt"],
            description=row["description"] or "",
            id=row["id"],
            status=TaskStatus(row["status"]),
            agent=row["agent"],
            result=row["result"],
            error=row["error"],
            retry_count=row["retry_count"] or 0,
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
            metadata=json.loads(row["metadata"] or "{}"),
        )
        return task