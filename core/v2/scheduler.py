"""V2 定时任务调度器 — 复用 legacy 解析逻辑，产出 V2 Task

隔离原则：
- 复用 legacy 的 ScheduleParser / ScheduledTask（纯逻辑，不改动）
- ScheduleStore 指向 v2 独立数据库（~/.supervisor/v2/schedules.db）
- runner 调用 runtime.submit() 创建 V2 Task
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

# 复用 legacy 纯逻辑（只读，不改动 legacy）
from scheduler.scheduler import ScheduleParser, ScheduleStore, ScheduledTask


class DispatchOutbox:
    """调度 outbox — 保证"写 intent → 提交任务"不丢

    崩溃恢复：daemon 重启后扫描 pending intent 重新提交（at-least-once）。
    幂等：UNIQUE(schedule_id, scheduled_run) 防同一次调度被两次执行。
    """

    def __init__(self, db_path: str | None = None):
        self._db_path = db_path or str(Path.home() / ".supervisor" / "v2" / "schedules.db")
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
            CREATE TABLE IF NOT EXISTS dispatch_intent (
                id TEXT PRIMARY KEY,
                schedule_id TEXT NOT NULL,
                scheduled_run TEXT NOT NULL,
                goal TEXT NOT NULL,
                status TEXT DEFAULT 'pending',  -- pending / dispatched
                task_id TEXT DEFAULT '',        -- 提交后的 task_id（防重复执行）
                created_at TEXT NOT NULL,
                UNIQUE(schedule_id, scheduled_run)
            )
        """)
        # 兼容旧表（无 task_id 列）
        cols = [r[1] for r in self._conn.execute("PRAGMA table_info(dispatch_intent)")]
        if "task_id" not in cols:
            self._conn.execute("ALTER TABLE dispatch_intent ADD COLUMN task_id TEXT DEFAULT ''")
        self._conn.commit()

    def add(self, schedule_id: str, scheduled_run: str, goal: str) -> str:
        """写入 dispatch intent（幂等：同一次调度重复 add 不报错）"""
        intent_id = uuid.uuid4().hex[:16]
        self._conn.execute("""
            INSERT OR IGNORE INTO dispatch_intent
                (id, schedule_id, scheduled_run, goal, status, created_at)
            VALUES (?, ?, ?, ?, 'pending', ?)
        """, (intent_id, schedule_id, scheduled_run, goal, datetime.now().isoformat()))
        self._conn.commit()
        return intent_id

    def record_task(self, intent_id: str, task_id: str) -> None:
        """记录提交后的 task_id（提交成功但未标记 dispatched 时防重复）"""
        self._conn.execute(
            "UPDATE dispatch_intent SET task_id=? WHERE id=?",
            (task_id, intent_id),
        )
        self._conn.commit()

    def mark_dispatched(self, intent_id: str) -> None:
        """标记 intent 已提交"""
        self._conn.execute(
            "UPDATE dispatch_intent SET status='dispatched' WHERE id = ?",
            (intent_id,),
        )
        self._conn.commit()

    def list_pending(self) -> list[dict]:
        """列出所有 pending intent（崩溃恢复用）"""
        rows = self._conn.execute(
            "SELECT * FROM dispatch_intent WHERE status='pending'"
        ).fetchall()
        return [dict(r) for r in rows]

    def has_dispatched(self, schedule_id: str, scheduled_run: str) -> bool:
        """检查某次调度是否已 dispatch（幂等判断）"""
        row = self._conn.execute(
            "SELECT id FROM dispatch_intent WHERE schedule_id=? AND scheduled_run=? AND status='dispatched'",
            (schedule_id, scheduled_run),
        ).fetchone()
        return row is not None


class V2Scheduler:
    """V2 定时任务调度器

    与 legacy 的区别：到期时通过 runtime.submit() 提交 V2 任务，
    走 V2 完整执行路径（含安全审批、验证）。
    """

    def __init__(
        self,
        submit: Callable[[str], str],
        db_path: str | None = None,
        check_interval: float = 15.0,
    ):
        self._submit = submit
        self._store = ScheduleStore(
            db_path or str(Path.home() / ".supervisor" / "v2" / "schedules.db")
        )
        self._outbox = DispatchOutbox(
            db_path or str(Path.home() / ".supervisor" / "v2" / "schedules.db")
        )
        self._check_interval = check_interval
        self._running = False
        self._task: asyncio.Task | None = None

    # ── 生命周期 ──────────────────────────────────

    async def start(self) -> None:
        """启动调度循环"""
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop())
        logging.info("V2 定时调度器已启动")

    async def stop(self) -> None:
        """停止调度循环"""
        self._running = False
        if self._task:
            self._task.cancel()
            self._task = None
        logging.info("V2 定时调度器已停止")

    async def _loop(self) -> None:
        """主循环"""
        while self._running:
            try:
                await self._check()
            except Exception as e:
                logging.error(f"V2 调度检查失败: {e}")
            await asyncio.sleep(self._check_interval)

    async def _check(self) -> None:
        """检查到期的定时任务，经 outbox 提交（幂等）"""
        now = datetime.now()
        for s in self._store.load_all():
            if not s.enabled or not s.next_run:
                continue
            try:
                next_time = datetime.fromisoformat(s.next_run)
            except ValueError:
                continue

            if now >= next_time:
                # 该次调度的唯一标识（用于幂等）
                scheduled_run = s.next_run

                # 幂等：同一次调度已 dispatch 过则不重复
                if self._outbox.has_dispatched(s.id, scheduled_run):
                    continue

                logging.info(f"V2 触发定时任务: {s.id[:8]} - {s.prompt[:40]}")
                # 1. 写 outbox intent（崩溃后可恢复）
                intent_id = self._outbox.add(s.id, scheduled_run, s.prompt)
                try:
                    # 2. 提交 V2 Task，记录 task_id（防提交后崩溃导致恢复重复）
                    task_id = self._submit(s.prompt)
                    if task_id:
                        self._outbox.record_task(intent_id, task_id)
                    # 3. 标记已提交
                    self._outbox.mark_dispatched(intent_id)
                except Exception as e:
                    logging.error(f"V2 定时任务提交失败: {e}")

                s.last_run = now.isoformat()
                s.run_count += 1
                parsed = ScheduleParser.parse(s.schedule)
                if parsed:
                    next_t = ScheduleParser.compute_next(*parsed)
                    s.next_run = next_t.isoformat() if next_t else ""
                self._store.save(s)

    def recover(self) -> int:
        """崩溃恢复：重提 pending intent（at-least-once）

        已记录 task_id 的 intent（提交成功但未标记）不重复提交，只标记 dispatched，
        避免恢复时重复执行。

        Returns:
            恢复提交的数量
        """
        pending = self._outbox.list_pending()
        recovered = 0
        for intent in pending:
            try:
                if intent.get("task_id"):
                    # 已提交过（有 task_id）→ 只标记，不重复执行
                    self._outbox.mark_dispatched(intent["id"])
                    continue
                task_id = self._submit(intent["goal"])
                if task_id:
                    self._outbox.record_task(intent["id"], task_id)
                self._outbox.mark_dispatched(intent["id"])
                recovered += 1
                logging.info(f"恢复调度 intent: {intent['id'][:8]}")
            except Exception as e:
                logging.error(f"恢复调度 intent 失败: {e}")
        return recovered

    # ── 管理接口（委托给 store）──────────────────

    def add(self, prompt: str, schedule: str, description: str = "") -> ScheduledTask:
        """添加定时任务"""
        return self._store_ops().add(prompt, schedule, description)

    def remove(self, id: str) -> bool:
        return self._store_ops().remove(id)

    def list(self) -> list[ScheduledTask]:
        return self._store.load_all()

    def toggle(self, id: str) -> bool:
        return self._store_ops().toggle(id)

    def _store_ops(self):
        """用 legacy TaskScheduler 的纯管理操作"""
        from scheduler.scheduler import TaskScheduler
        return TaskScheduler(runner=lambda p: None, store=self._store)