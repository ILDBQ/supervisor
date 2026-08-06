"""V2 定时任务调度器 — 复用 legacy 解析逻辑，产出 V2 Task

隔离原则：
- 复用 legacy 的 ScheduleParser / ScheduledTask（纯逻辑，不改动）
- ScheduleStore 指向 v2 独立数据库（~/.supervisor/v2/schedules.db）
- runner 调用 runtime.submit() 创建 V2 Task
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

# 复用 legacy 纯逻辑（只读，不改动 legacy）
from scheduler.scheduler import ScheduleParser, ScheduleStore, ScheduledTask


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
        """检查到期的定时任务，提交 V2 Task"""
        now = datetime.now()
        for s in self._store.load_all():
            if not s.enabled or not s.next_run:
                continue
            try:
                next_time = datetime.fromisoformat(s.next_run)
            except ValueError:
                continue

            if now >= next_time:
                logging.info(f"V2 触发定时任务: {s.id[:8]} - {s.prompt[:40]}")
                try:
                    self._submit(s.prompt)  # 提交 V2 Task
                except Exception as e:
                    logging.error(f"V2 定时任务提交失败: {e}")

                s.last_run = now.isoformat()
                s.run_count += 1
                parsed = ScheduleParser.parse(s.schedule)
                if parsed:
                    next_t = ScheduleParser.compute_next(*parsed)
                    s.next_run = next_t.isoformat() if next_t else ""
                self._store.save(s)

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