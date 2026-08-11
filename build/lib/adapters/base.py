"""BaseAdapter 抽象基类 — 所有工具适配器的统一接口"""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from core.task import Task


@dataclass
class Capability:
    """能力标签 — 描述一个适配器能做什么"""
    name: str
    description: str = ""


@dataclass
class TaskResult:
    """任务执行结果"""
    success: bool
    output: str = ""
    error: str = ""
    files_modified: list[str] = field(default_factory=list)
    commands_executed: list[str] = field(default_factory=list)
    raw_output: str = ""


class BaseAdapter(ABC):
    """所有工具适配器必须继承此类"""

    name: str = "base"
    display_name: str = "Base"
    capabilities: list[Capability] = []
    timeout: int = 300  # 默认超时 5 分钟

    def __init__(self):
        self._processes: dict[str, asyncio.subprocess.Process] = {}

    @abstractmethod
    async def run(self, task: Task) -> TaskResult:
        """执行任务，返回结果"""
        ...

    async def cancel(self, task_id: str) -> bool:
        """取消正在运行的任务"""
        proc = self._processes.pop(task_id, None)
        if proc is None:
            return False
        try:
            proc.kill()
            await proc.wait()
            return True
        except Exception:
            return False

    def _track_process(self, task_id: str, proc: asyncio.subprocess.Process) -> None:
        """跟踪子进程，供取消时使用"""
        self._processes[task_id] = proc

    def _untrack_process(self, task_id: str) -> None:
        """取消跟踪"""
        self._processes.pop(task_id, None)

    async def health_check(self) -> bool:
        """检查适配器是否可用"""
        return True

    def __repr__(self) -> str:
        caps = ", ".join(c.name for c in self.capabilities)
        return f"<{self.__class__.__name__} name={self.name} capabilities=[{caps}]>"