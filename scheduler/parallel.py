"""并行调度器 — 并发控制、进度跟踪、队列管理"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

from core.task import Task, TaskStatus


@dataclass
class BatchProgress:
    """批量任务进度"""
    total: int = 0
    completed: int = 0
    failed: int = 0
    running: int = 0
    pending: int = 0
    rejected: int = 0
    start_time: datetime = field(default_factory=datetime.now)

    @property
    def elapsed(self) -> float:
        return (datetime.now() - self.start_time).total_seconds()

    @property
    def progress_pct(self) -> float:
        done = self.completed + self.failed + self.rejected
        if self.total == 0:
            return 0.0
        return round(done / self.total * 100, 1)

    def update(self, task: Task) -> None:
        """根据任务状态更新进度"""
        if task.status == TaskStatus.COMPLETED:
            self.completed += 1
        elif task.status == TaskStatus.FAILED:
            self.failed += 1
        elif task.status == TaskStatus.REJECTED:
            self.rejected += 1
        elif task.status in (TaskStatus.RUNNING, TaskStatus.REVIEWING, TaskStatus.AWAITING_USER):
            self.running += 1
        elif task.status == TaskStatus.PENDING:
            self.pending += 1

    def to_dict(self) -> dict:
        return {
            "total": self.total,
            "completed": self.completed,
            "failed": self.failed,
            "running": self.running,
            "pending": self.pending,
            "rejected": self.rejected,
            "progress": self.progress_pct,
            "elapsed": round(self.elapsed, 1),
        }

    def __str__(self) -> str:
        return (
            f"[{self.progress_pct:5.1f}%] "
            f"{self.completed} OK / {self.failed} FAIL / {self.rejected} REJ"
            f" / {self.running} RUN / {self.pending} PEND"
            f" ({self.elapsed:.1f}s)"
        )


class ParallelScheduler:
    """并行调度器 — 管理批量任务的并发执行"""

    def __init__(self, max_concurrent: int = 3):
        self.max_concurrent = max_concurrent
        self._semaphore: asyncio.Semaphore | None = None
        self._progress: BatchProgress | None = None
        self._on_progress: Callable[[BatchProgress], None] | None = None
        self._cancelled = False

    def set_progress_callback(self, callback: Callable[[BatchProgress], None]) -> None:
        """设置进度回调"""
        self._on_progress = callback

    @property
    def progress(self) -> BatchProgress | None:
        return self._progress

    async def run_batch(
        self,
        tasks: list[Task],
        runner: Callable[[Task], Task],
    ) -> list[Task]:
        """并行执行一批任务，带并发控制

        Args:
            tasks: 待执行的任务列表
            runner: 执行单个任务的函数 (如 supervisor.run_task)

        Returns:
            完成后的任务列表
        """
        self._cancelled = False
        self._progress = BatchProgress(total=len(tasks))
        self._semaphore = asyncio.Semaphore(self.max_concurrent)

        async def _run_one(task: Task) -> Task:
            """在信号量控制下执行单个任务"""
            if self._cancelled:
                return task

            async with self._semaphore:
                if self._cancelled:
                    return task
                task = await runner(task)
                self._progress.update(task)
                if self._on_progress:
                    self._on_progress(self._progress)
                return task

        # 创建所有任务协程
        coros = [_run_one(t) for t in tasks]

        # 并发执行
        results = await asyncio.gather(*coros, return_exceptions=True)

        # 处理异常
        final: list[Task] = []
        for r in results:
            if isinstance(r, Exception):
                final.append(tasks[results.index(r)])
            else:
                final.append(r)

        return final

    def cancel(self) -> None:
        """取消所有正在运行的任务"""
        self._cancelled = True