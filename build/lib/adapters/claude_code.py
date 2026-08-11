"""Claude Code 适配器 — 通过 claude CLI 非交互模式执行任务"""

from __future__ import annotations

import asyncio
import os
import shutil

from adapters.base import BaseAdapter, Capability, TaskResult
from core.task import Task


class ClaudeCodeAdapter(BaseAdapter):
    name = "claude_code"
    display_name = "Claude Code"
    capabilities = [
        Capability("coding", "编写代码"),
        Capability("debug", "调试代码"),
        Capability("review", "代码审查"),
        Capability("security", "安全分析"),
        Capability("general", "通用任务"),
    ]
    timeout = 300

    def __init__(self, command: str | None = None):
        super().__init__()
        self._command = command or self._find_command()

    @staticmethod
    def _find_command() -> str:
        """查找 claude 可执行文件路径"""
        # 优先用 shutil.which 查找 PATH
        found = shutil.which("claude")
        if found:
            return found
        # 兜底
        return "claude"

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
        """通过 claude -p 非交互模式执行任务"""
        try:
            returncode, stdout, stderr = await self._run_subprocess(
                task.id, [self._command, "-p", task.prompt]
            )
        except asyncio.TimeoutError:
            return TaskResult(
                success=False,
                error=f"任务超时 (>{self.timeout}s)",
                raw_output="",
            )

        if returncode != 0:
            return TaskResult(
                success=False,
                output=stdout,
                error=stderr or f"进程退出码: {returncode}",
                raw_output=stdout,
            )

        return TaskResult(
            success=True,
            output=stdout,
            raw_output=stdout,
        )

    async def health_check(self) -> bool:
        """检查 claude CLI 是否可用"""
        try:
            returncode, stdout, stderr = await self._run_subprocess(
                "health", [self._command, "--version"]
            )
            return returncode == 0
        except Exception:
            return False