"""OpenCode 适配器 — 通过 opencode run CLI 非交互模式执行任务"""

from __future__ import annotations

import asyncio
import os
import shutil

from adapters.base import BaseAdapter, Capability, TaskResult
from core.task import Task


class OpenCodeAdapter(BaseAdapter):
    name = "opencode"
    display_name = "OpenCode"
    capabilities = [
        Capability("coding", "编写代码"),
        Capability("general", "通用任务"),
    ]
    timeout = 300

    def __init__(self, command: str | None = None):
        super().__init__()
        self._command = command or shutil.which("opencode") or "opencode"

    async def _run_subprocess(self, task_id: str, args: list[str]) -> tuple[int, str, str]:
        """运行子进程（跨平台兼容），支持取消"""
        from worker.process_wrapper import ProcessWrapper
        proc = await asyncio.create_subprocess_exec(
            *ProcessWrapper.resolve_exec_args(args),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=os.getcwd(),
        )
        self._track_process(task_id, proc)

        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=self.timeout
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise
        finally:
            self._untrack_process(task_id)

        return (
            proc.returncode or 0,
            stdout.decode("utf-8", errors="replace"),
            stderr.decode("utf-8", errors="replace"),
        )

    async def run(self, task: Task) -> TaskResult:
        """通过 opencode run 非交互模式执行任务"""
        try:
            returncode, stdout, stderr = await self._run_subprocess(
                task.id, [self._command, "run", task.prompt]
            )
        except asyncio.TimeoutError:
            return TaskResult(
                success=False,
                error=f"任务超时 (>{self.timeout}s)",
            )

        if returncode != 0:
            return TaskResult(
                success=False,
                output=stdout,
                error=stderr or f"退出码: {returncode}",
                raw_output=stdout,
            )

        return TaskResult(
            success=True,
            output=stdout,
            raw_output=stdout,
        )

    async def health_check(self) -> bool:
        """检查 opencode CLI 是否可用"""
        try:
            returncode, stdout, stderr = await self._run_subprocess(
                "health", [self._command, "--version"]
            )
            return returncode == 0
        except Exception:
            return False