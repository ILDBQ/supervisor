"""进度监控器 — 跟踪任务执行状态"""

from __future__ import annotations

import asyncio
from datetime import datetime


class TaskMonitor:
    """任务进度监控器"""

    def __init__(self, timeout: int = 300):
        self.timeout = timeout
        self._start_times: dict[str, datetime] = {}
        self._callbacks: dict[str, list[callable]] = {}

    def start_monitoring(self, task_id: str) -> None:
        """开始监控一个任务"""
        self._start_times[task_id] = datetime.now()

    def stop_monitoring(self, task_id: str) -> dict:
        """停止监控，返回统计数据"""
        start = self._start_times.pop(task_id, None)
        if not start:
            return {}
        elapsed = (datetime.now() - start).total_seconds()
        return {"elapsed_seconds": elapsed, "timeout": self.timeout}

    def is_timed_out(self, task_id: str) -> bool:
        """检查任务是否超时"""
        start = self._start_times.get(task_id)
        if not start:
            return False
        elapsed = (datetime.now() - start).total_seconds()
        return elapsed > self.timeout