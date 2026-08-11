"""ProcessWrapper — CLI 工具通用适配层

定位：监控和日志层，不是安全边界。
能力：捕获 stdout/stderr、文件写入、命令执行事件。
限制：无法拦截直接系统调用、原生 DLL 加载、内存注入等。
"""

from __future__ import annotations

import asyncio
import os
import signal
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import AsyncIterator


@dataclass
class ProcessEvent:
    """进程产生的事件"""
    sequence: int
    event_type: str
    timestamp: float
    data: dict = field(default_factory=dict)
    source: str = "WORKER"


@dataclass
class ProcessResult:
    """进程执行结果"""
    returncode: int
    stdout: str
    stderr: str
    events: list[ProcessEvent]
    duration: float
    cancelled: bool = False


class ProcessWrapper:
    """CLI 进程包装器

    用法:
        wrapper = ProcessWrapper()
        result = await wrapper.run(["claude", "-p", "hello"], timeout=120)
    """

    def __init__(self):
        self._processes: dict[str, asyncio.subprocess.Process] = {}

    @staticmethod
    def resolve_exec_args(args: list[str]) -> list[str]:
        """解析执行参数，处理 Windows .cmd/.bat shim

        npm 安装的 CLI（claude/codex/opencode）在 Windows 上是 .CMD 批处理
        文件，create_subprocess_exec 不能直接执行，需经 cmd.exe 包装。
        """
        if os.name == "nt" and args:
            first = args[0].lower()
            if first.endswith((".cmd", ".bat")):
                return ["cmd", "/c"] + args
        return args

    async def run(
        self,
        args: list[str],
        task_id: str = "",
        timeout: int = 300,
        cwd: str | None = None,
        env: dict | None = None,
    ) -> ProcessResult:
        """运行 CLI 进程并捕获事件

        Args:
            args: 命令行参数
            task_id: 任务标识（用于取消）
            timeout: 超时秒数
            cwd: 工作目录
            env: 环境变量

        Returns:
            ProcessResult 包含输出和事件流
        """
        events: list[ProcessEvent] = []
        seq = [0]  # 用列表实现闭包中的可变变量

        def _event(etype: str, data: dict) -> None:
            seq[0] += 1
            events.append(ProcessEvent(
                sequence=seq[0],
                event_type=etype,
                timestamp=time.time(),
                data=data,
            ))

        _event("attempt.started", {"args": args, "task_id": task_id, "timeout": timeout})

        start_time = time.time()
        cancelled = False

        try:
            exec_args = self.resolve_exec_args(args)
            # start_new_session=True：子进程成为独立进程组/会话领导，
            # 使 cancel 的 killpg 只杀子进程组，不误杀 runner/父进程
            proc = await asyncio.create_subprocess_exec(
                *exec_args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=cwd,
                env=env,
                start_new_session=True,
            )
            self._processes[task_id] = proc

            stdout = stderr = None
            try:
                stdout, stderr = await asyncio.wait_for(
                    proc.communicate(), timeout=timeout
                )
            except asyncio.TimeoutError:
                _event("timeout.reached", {"timeout": timeout})
                proc.kill()
                await proc.wait()
                cancelled = True

            duration = time.time() - start_time

            stdout_str = stdout.decode("utf-8", errors="replace") if stdout else ""
            stderr_str = stderr.decode("utf-8", errors="replace") if stderr else ""

            # 捕获 stdout 中的日志事件
            if stdout_str:
                _event("log.output", {
                    "stream": "stdout",
                    "size": len(stdout_str),
                    "preview": stdout_str[:200],
                })

            if stderr_str:
                _event("log.output", {
                    "stream": "stderr",
                    "size": len(stderr_str),
                    "preview": stderr_str[:200],
                })

            returncode = proc.returncode or 0

            if cancelled:
                _event("attempt.cancelled", {"reason": "timeout", "duration": duration})
            elif returncode != 0:
                _event("attempt.failed", {
                    "returncode": returncode,
                    "duration": duration,
                    "stderr": stderr_str[:200],
                })
            else:
                _event("attempt.completed", {
                    "returncode": returncode,
                    "duration": duration,
                    "stdout_size": len(stdout_str),
                })

            return ProcessResult(
                returncode=returncode,
                stdout=stdout_str,
                stderr=stderr_str,
                events=events,
                duration=duration,
                cancelled=cancelled,
            )

        except FileNotFoundError:
            _event("attempt.failed", {"error": f"命令不存在: {args[0]}"})
            return ProcessResult(
                returncode=-1,
                stdout="",
                stderr=f"命令不存在: {args[0]}",
                events=events,
                duration=time.time() - start_time,
            )
        except Exception as e:
            _event("attempt.failed", {"error": str(e)})
            return ProcessResult(
                returncode=-1,
                stdout="",
                stderr=str(e),
                events=events,
                duration=time.time() - start_time,
            )
        finally:
            self._processes.pop(task_id, None)

    async def cancel(self, task_id: str) -> bool:
        """取消正在运行的进程（带超时，避免挂起）"""
        proc = self._processes.get(task_id)
        if not proc:
            return False
        try:
            if os.name == "nt":
                # Windows: 用 taskkill 终止进程树
                try:
                    proc_task = await asyncio.create_subprocess_exec(
                        "taskkill", "/T", "/F", "/PID", str(proc.pid),
                        stdout=asyncio.subprocess.DEVNULL,
                        stderr=asyncio.subprocess.DEVNULL,
                    )
                    await asyncio.wait_for(proc_task.wait(), timeout=5)
                except (asyncio.TimeoutError, FileNotFoundError):
                    # taskkill 缺失或超时 — 直接 kill
                    proc.kill()
            else:
                # Linux/Mac: 发送 SIGTERM 到进程组
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                except AttributeError:
                    proc.kill()
            # 等待进程退出（带超时，防止残留进程挂起）
            try:
                await asyncio.wait_for(proc.wait(), timeout=5)
            except asyncio.TimeoutError:
                # 进程未响应 TERM — 强杀
                proc.kill()
                await asyncio.wait_for(proc.wait(), timeout=5)
            return True
        except Exception:
            try:
                proc.kill()
                await asyncio.wait_for(proc.wait(), timeout=5)
                return True
            except Exception:
                return False