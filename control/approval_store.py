"""ApprovalStore — 审批请求 SQLite 持久化

让审批请求跨 daemon 重启可查。daemon 重启后，待审批请求仍在
数据库中可见，用户可继续处理（虽然后续执行需重提）。
"""

from __future__ import annotations

import os
import sqlite3
import threading
from datetime import datetime
from pathlib import Path


class ApprovalStore:
    """审批请求持久化存储"""

    def __init__(self, db_path: str | None = None):
        self._db_path = db_path or str(Path.home() / ".supervisor" / "v2" / "approvals.db")
        self._local = threading.local()
        self._init_db()

    @property
    def _conn(self) -> sqlite3.Connection:
        if not hasattr(self._local, "conn") or self._local.conn is None:
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
            self._local.conn = sqlite3.connect(self._db_path)
            self._local.conn.row_factory = sqlite3.Row
            self._local.conn.execute("PRAGMA journal_mode=WAL")
        return self._local.conn

    def _init_db(self) -> None:
        self._conn.execute("""
            CREATE TABLE IF NOT EXISTS approvals (
                id TEXT PRIMARY KEY,
                attempt_id TEXT NOT NULL,
                action TEXT NOT NULL,
                target TEXT NOT NULL,
                risk_level TEXT NOT NULL,
                context TEXT DEFAULT '',
                status TEXT DEFAULT 'pending',  -- pending / approved / rejected
                created_at TEXT NOT NULL,
                resolved_at TEXT
            )
        """)
        self._conn.commit()

    def save(self, req_id: str, attempt_id: str, action: str, target: str,
             risk_level: str, context: str) -> None:
        """写入审批请求（幂等：同 id 覆盖）"""
        self._conn.execute("""
            INSERT INTO approvals (id, attempt_id, action, target, risk_level,
                                   context, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
            ON CONFLICT(id) DO UPDATE SET
                action = excluded.action,
                target = excluded.target,
                risk_level = excluded.risk_level,
                context = excluded.context
        """, (req_id, attempt_id, action, target, risk_level,
              context, datetime.now().isoformat()))
        self._conn.commit()

    def mark_resolved(self, req_id: str, status: str) -> None:
        """标记审批已决议（approved / rejected）"""
        self._conn.execute("""
            UPDATE approvals SET status=?, resolved_at=? WHERE id=?
        """, (status, datetime.now().isoformat(), req_id))
        self._conn.commit()

    def list_pending(self) -> list[dict]:
        """列出待审批请求"""
        rows = self._conn.execute(
            "SELECT * FROM approvals WHERE status='pending' ORDER BY created_at"
        ).fetchall()
        return [dict(r) for r in rows]

    def get(self, req_id: str) -> dict | None:
        row = self._conn.execute(
            "SELECT * FROM approvals WHERE id=?", (req_id,)
        ).fetchone()
        return dict(row) if row else None

    def pending_count(self) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) as c FROM approvals WHERE status='pending'"
        ).fetchone()
        return row["c"] if row else 0

    def close(self) -> None:
        """显式关闭连接（避免文件被锁）"""
        try:
            conn = getattr(self._local, "conn", None)
            if conn is not None:
                conn.close()
                self._local.conn = None
        except Exception:
            pass