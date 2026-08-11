"""定时任务调度器 — 支持 cron / interval / daily / weekly 模式"""

from __future__ import annotations

import asyncio
import logging
import re
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable
from uuid import uuid4


@dataclass
class ScheduledTask:
    """定时任务定义"""
    id: str = ""
    prompt: str = ""
    schedule: str = ""          # 调度表达式
    schedule_type: str = ""     # interval / daily / weekly / cron
    schedule_value: str = ""    # 解析后的值
    enabled: bool = True
    created_at: str = ""
    last_run: str = ""
    next_run: str = ""
    run_count: int = 0
    description: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "prompt": self.prompt[:60],
            "schedule": self.schedule,
            "enabled": self.enabled,
            "last_run": self.last_run,
            "next_run": self.next_run,
            "run_count": self.run_count,
            "description": self.description,
        }


class ScheduleStore:
    """定时任务持久化存储"""

    def __init__(self, db_path: str | None = None):
        self._db_path = db_path or str(Path.home() / ".supervisor" / "schedules.db")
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
            CREATE TABLE IF NOT EXISTS schedules (
                id TEXT PRIMARY KEY,
                prompt TEXT NOT NULL,
                schedule TEXT NOT NULL,
                schedule_type TEXT NOT NULL,
                schedule_value TEXT NOT NULL,
                enabled INTEGER DEFAULT 1,
                created_at TEXT NOT NULL,
                last_run TEXT DEFAULT '',
                next_run TEXT DEFAULT '',
                run_count INTEGER DEFAULT 0,
                description TEXT DEFAULT ''
            )
        """)
        self._conn.commit()

    def save(self, s: ScheduledTask) -> None:
        self._conn.execute("""
            INSERT INTO schedules
                (id, prompt, schedule, schedule_type, schedule_value,
                 enabled, created_at, last_run, next_run, run_count, description)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                enabled = excluded.enabled,
                last_run = excluded.last_run,
                next_run = excluded.next_run,
                run_count = excluded.run_count
        """, (
            s.id, s.prompt, s.schedule, s.schedule_type, s.schedule_value,
            int(s.enabled), s.created_at, s.last_run, s.next_run,
            s.run_count, s.description,
        ))
        self._conn.commit()

    def load_all(self) -> list[ScheduledTask]:
        rows = self._conn.execute(
            "SELECT * FROM schedules ORDER BY created_at DESC"
        ).fetchall()
        return [self._row_to_schedule(r) for r in rows]

    def load(self, id: str) -> ScheduledTask | None:
        row = self._conn.execute(
            "SELECT * FROM schedules WHERE id = ?", (id,)
        ).fetchone()
        return self._row_to_schedule(row) if row else None

    def delete(self, id: str) -> None:
        self._conn.execute("DELETE FROM schedules WHERE id = ?", (id,))
        self._conn.commit()

    @staticmethod
    def _row_to_schedule(row: sqlite3.Row) -> ScheduledTask:
        return ScheduledTask(
            id=row["id"],
            prompt=row["prompt"],
            schedule=row["schedule"],
            schedule_type=row["schedule_type"],
            schedule_value=row["schedule_value"],
            enabled=bool(row["enabled"]),
            created_at=row["created_at"],
            last_run=row["last_run"],
            next_run=row["next_run"],
            run_count=row["run_count"] or 0,
            description=row["description"] or "",
        )


class ScheduleParser:
    """调度表达式解析器"""

    @staticmethod
    def parse(expression: str) -> tuple[str, str] | None:
        """解析调度表达式，返回 (type, value) 或 None"""
        # interval:300 (每300秒)
        m = re.match(r"interval[:\s]*(\d+)", expression, re.IGNORECASE)
        if m:
            return ("interval", m.group(1))

        # daily:09:00 (每天9:00)
        m = re.match(r"daily[:\s]*(\d{1,2}):(\d{2})", expression, re.IGNORECASE)
        if m:
            return ("daily", f"{int(m.group(1)):02d}:{m.group(2)}")

        # weekly:1:09:00 (每周一9:00, 0=周一)
        m = re.match(r"weekly[:\s]*(\d)[:\s]*(\d{1,2}):(\d{2})", expression, re.IGNORECASE)
        if m:
            return ("weekly", f"{m.group(1)}:{int(m.group(2)):02d}:{m.group(3)}")

        # hourly:15 (每15分钟)
        m = re.match(r"hourly[:\s]*(\d+)", expression, re.IGNORECASE)
        if m:
            return ("interval", str(int(m.group(1)) * 60))

        return None

    @staticmethod
    def compute_next(schedule_type: str, schedule_value: str) -> datetime | None:
        """计算下次运行时间"""
        now = datetime.now()

        if schedule_type == "interval":
            seconds = int(schedule_value)
            return now + timedelta(seconds=seconds)

        elif schedule_type == "daily":
            parts = schedule_value.split(":")
            target = now.replace(hour=int(parts[0]), minute=int(parts[1]), second=0, microsecond=0)
            if target <= now:
                target += timedelta(days=1)
            return target

        elif schedule_type == "weekly":
            parts = schedule_value.split(":")
            target_dow = int(parts[0])
            target = now.replace(hour=int(parts[1]), minute=int(parts[2]), second=0, microsecond=0)
            days_ahead = (target_dow - now.weekday()) % 7
            if days_ahead == 0 and target <= now:
                days_ahead = 7
            target += timedelta(days=days_ahead)
            return target

        return None

    @staticmethod
    def describe(expression: str) -> str:
        """生成人类可读的描述"""
        parsed = ScheduleParser.parse(expression)
        if not parsed:
            return expression

        stype, sval = parsed
        if stype == "interval":
            secs = int(sval)
            if secs < 60:
                return f"每 {secs} 秒"
            elif secs < 3600:
                return f"每 {secs // 60} 分钟"
            else:
                return f"每 {secs // 3600} 小时"
        elif stype == "daily":
            return f"每天 {sval}"
        elif stype == "weekly":
            days = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
            parts = sval.split(":")
            return f"每{days[int(parts[0])]} {parts[1]}:{parts[2]}"
        return expression


class TaskScheduler:
    """定时任务调度器"""

    def __init__(
        self,
        runner: Callable[[str], None],
        store: ScheduleStore | None = None,
    ):
        self.runner = runner
        self.store = store or ScheduleStore()
        self._running = False
        self._task: asyncio.Task | None = None
        self._check_interval = 15  # 每15秒检查一次

    async def start(self) -> None:
        """启动调度器"""
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop())
        logging.info("定时任务调度器已启动")

    async def stop(self) -> None:
        """停止调度器"""
        self._running = False
        if self._task:
            self._task.cancel()
            self._task = None
        logging.info("定时任务调度器已停止")

    async def _loop(self) -> None:
        """主循环"""
        while self._running:
            try:
                await self._check_schedules()
            except Exception as e:
                logging.error(f"定时任务检查失败: {e}")
            await asyncio.sleep(self._check_interval)

    async def _check_schedules(self) -> None:
        """检查所有启用的定时任务，触发到期的任务"""
        now = datetime.now()
        schedules = self.store.load_all()

        for s in schedules:
            if not s.enabled:
                continue

            if not s.next_run:
                # 首次运行，计算下次时间
                parsed = ScheduleParser.parse(s.schedule)
                if parsed:
                    next_time = ScheduleParser.compute_next(*parsed)
                    if next_time:
                        s.next_run = next_time.isoformat()
                        self.store.save(s)
                continue

            try:
                next_time = datetime.fromisoformat(s.next_run)
            except ValueError:
                continue

            if now >= next_time:
                # 到期，执行任务
                logging.info(f"触发定时任务: {s.id[:8]} - {s.prompt[:40]}")
                try:
                    self.runner(s.prompt)
                except Exception as e:
                    logging.error(f"定时任务执行失败: {e}")

                # 更新状态
                s.last_run = now.isoformat()
                s.run_count += 1
                parsed = ScheduleParser.parse(s.schedule)
                if parsed:
                    next_time = ScheduleParser.compute_next(*parsed)
                    s.next_run = next_time.isoformat() if next_time else ""
                self.store.save(s)

    # ── 管理接口 ──────────────────────────────────

    def add(self, prompt: str, schedule: str, description: str = "") -> ScheduledTask:
        """添加定时任务"""
        parsed = ScheduleParser.parse(schedule)
        if not parsed:
            raise ValueError(f"无效的调度表达式: {schedule}")

        stype, sval = parsed
        now = datetime.now()
        next_time = ScheduleParser.compute_next(stype, sval)

        s = ScheduledTask(
            id=uuid4().hex[:8],
            prompt=prompt,
            schedule=schedule,
            schedule_type=stype,
            schedule_value=sval,
            enabled=True,
            created_at=now.isoformat(),
            next_run=next_time.isoformat() if next_time else "",
            description=description or ScheduleParser.describe(schedule),
        )
        self.store.save(s)
        return s

    def remove(self, id: str) -> bool:
        """删除定时任务"""
        s = self.store.load(id)
        if s:
            self.store.delete(id)
            return True
        return False

    def list(self) -> list[ScheduledTask]:
        """列出所有定时任务"""
        return self.store.load_all()

    def toggle(self, id: str) -> bool:
        """启用/禁用定时任务"""
        s = self.store.load(id)
        if not s:
            return False
        s.enabled = not s.enabled
        self.store.save(s)
        return True