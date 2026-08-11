"""Executors — 受限执行器 (Windows Job Object 进程隔离)

无 Docker 时的替代方案：
- Windows: Job Object (KILL_ON_JOB_CLOSE + 内存/进程数/CPU 限制)
- Linux/Mac: process group + resource limits

正确做法：用 CreateProcessW(CREATE_SUSPENDED) 启动子进程，
将其 AssignProcessToJobObject 后再恢复，父进程不受影响。
"""

from __future__ import annotations

import asyncio
import ctypes
import os
import signal
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass, field
from typing import Any


# ── Windows API 定义 ─────────────────────────────

class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_longlong),
        ("PerJobUserTimeLimit", ctypes.c_longlong),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", ctypes.c_byte * 48),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    ]


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD),
        ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD),
        ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.POINTER(ctypes.c_byte)),
        ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    ]


# Limit flags
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200

CREATE_SUSPENDED = 0x00000004
CREATE_NO_WINDOW = 0x08000000
STARTF_USESTDHANDLES = 0x00000100

JOBOBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9

# Windows 专用 API — 非 Windows 平台导入为 None，避免 import 崩溃
_kernel32 = None
if sys.platform == "win32":
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


def _setup_windows_api():
    """配置 ctypes 函数签名（仅 Windows）"""
    if _kernel32 is None:
        return
    _kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE

    _kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD
    ]
    _kernel32.SetInformationJobObject.restype = wintypes.BOOL

    _kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _kernel32.AssignProcessToJobObject.restype = wintypes.BOOL

    _kernel32.CreateProcessW.argtypes = [
        wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.LPVOID, wintypes.LPVOID,
        wintypes.BOOL, wintypes.DWORD, wintypes.LPVOID, wintypes.LPCWSTR,
        ctypes.POINTER(STARTUPINFOW), ctypes.POINTER(PROCESS_INFORMATION)
    ]
    _kernel32.CreateProcessW.restype = wintypes.BOOL

    _kernel32.ResumeThread.argtypes = [wintypes.HANDLE]
    _kernel32.ResumeThread.restype = wintypes.DWORD

    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL

    _kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _kernel32.TerminateProcess.restype = wintypes.BOOL

    _kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    _kernel32.GetExitCodeProcess.restype = wintypes.BOOL

    _kernel32.CreatePipe.argtypes = [ctypes.POINTER(wintypes.HANDLE),
                                     ctypes.POINTER(wintypes.HANDLE),
                                     wintypes.LPVOID, wintypes.DWORD]
    _kernel32.CreatePipe.restype = wintypes.BOOL

    _kernel32.ReadFile.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                                   ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    _kernel32.ReadFile.restype = wintypes.BOOL

    _kernel32.SetHandleInformation.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD]
    _kernel32.SetHandleInformation.restype = wintypes.BOOL


@dataclass
class ExecutorLimits:
    """执行器资源限制"""
    max_memory_mb: int = 512
    max_processes: int = 10
    max_cpu_percent: int = 80
    timeout: int = 300


@dataclass
class ExecutorResult:
    """执行器结果"""
    success: bool
    returncode: int = 0
    stdout: str = ""
    stderr: str = ""
    duration: float = 0.0
    terminated: bool = False
    reason: str = ""


class JobObject:
    """Windows Job Object 封装 — 进程树隔离 + 资源限制"""

    def __init__(self):
        self._handle = None
        if sys.platform == "win32":
            _setup_windows_api()

    def create(self, limits: ExecutorLimits | None = None) -> bool:
        if sys.platform != "win32":
            return False
        limits = limits or ExecutorLimits()
        try:
            self._handle = _kernel32.CreateJobObjectW(None, None)
            if not self._handle:
                return False

            info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            info.BasicLimitInformation.LimitFlags = (
                JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                | JOB_OBJECT_LIMIT_ACTIVE_PROCESS
                | JOB_OBJECT_LIMIT_JOB_MEMORY
            )
            info.BasicLimitInformation.ActiveProcessLimit = limits.max_processes
            info.JobMemoryLimit = limits.max_memory_mb * 1024 * 1024

            ok = _kernel32.SetInformationJobObject(
                self._handle, JOBOBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
                ctypes.byref(info), ctypes.sizeof(info)
            )
            return bool(ok)
        except Exception:
            return False

    def assign_process(self, proc_handle) -> bool:
        """将进程分配到 Job"""
        if not self._handle:
            return False
        return bool(_kernel32.AssignProcessToJobObject(self._handle, proc_handle))

    def terminate_all(self) -> None:
        """终止 Job 内所有进程并关闭"""
        if self._handle:
            _kernel32.CloseHandle(self._handle)  # KILL_ON_JOB_CLOSE
            self._handle = None

    def close(self) -> None:
        self.terminate_all()


def _spawn_in_job(job: JobObject, command: list[str], cwd: str) -> tuple[PROCESS_INFORMATION | None, tuple]:
    """用 CreateProcessW(CREATE_SUSPENDED) 启动进程并分配到 Job，带 stdout/stderr 管道"""
    # 创建 stdout/stderr 管道
    # 子进程需要继承 write 端；父进程的 read 端不继承
    HANDLE_FLAG_INHERIT = 0x00000001

    read_pipe = wintypes.HANDLE()
    write_pipe = wintypes.HANDLE()
    _kernel32.CreatePipe(ctypes.byref(read_pipe), ctypes.byref(write_pipe), None, 0)
    _kernel32.SetHandleInformation(write_pipe, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT)
    _kernel32.SetHandleInformation(read_pipe, HANDLE_FLAG_INHERIT, 0)

    err_read = wintypes.HANDLE()
    err_write = wintypes.HANDLE()
    _kernel32.CreatePipe(ctypes.byref(err_read), ctypes.byref(err_write), None, 0)
    _kernel32.SetHandleInformation(err_write, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT)
    _kernel32.SetHandleInformation(err_read, HANDLE_FLAG_INHERIT, 0)

    exe = command[0]
    args = subprocess.list2cmdline(command)

    si = STARTUPINFOW()
    si.cb = ctypes.sizeof(STARTUPINFOW)
    si.dwFlags = STARTF_USESTDHANDLES
    si.hStdOutput = write_pipe
    si.hStdError = err_write
    si.hStdInput = None  # 子进程无 stdin
    pi = PROCESS_INFORMATION()

    # lpApplicationName=None: 从命令行第一个 token 搜索 PATH
    ok = _kernel32.CreateProcessW(
        None, args, None, None, True,
        CREATE_SUSPENDED | CREATE_NO_WINDOW,
        None, cwd, ctypes.byref(si), ctypes.byref(pi)
    )
    # 关闭子进程的写端句柄（父进程不再需要）
    _kernel32.CloseHandle(write_pipe)
    _kernel32.CloseHandle(err_write)

    if not ok:
        _kernel32.CloseHandle(read_pipe)
        _kernel32.CloseHandle(err_read)
        return None, (None, None)

    # 分配到 Job
    if not job.assign_process(pi.hProcess):
        _kernel32.TerminateProcess(pi.hProcess, 1)
        return None, (None, None)

    # 恢复线程
    _kernel32.ResumeThread(pi.hThread)
    _kernel32.CloseHandle(pi.hThread)

    return pi, (read_pipe, err_read)


def _read_pipe(handle) -> bytes:
    """从管道句柄读取所有数据"""
    chunks = []
    while True:
        buf = ctypes.create_string_buffer(4096)
        read = wintypes.DWORD(0)
        ok = _kernel32.ReadFile(handle, buf, 4096, ctypes.byref(read), None)
        if not ok or read.value == 0:
            break
        chunks.append(buf.raw[:read.value])
    return b"".join(chunks)


class RestrictedExecutor:
    """受限执行器 — 隔离 Agent 进程，防止逃逸"""

    def __init__(self, limits: ExecutorLimits | None = None, allow_network: bool = False):
        self.limits = limits or ExecutorLimits()
        self.allow_network = allow_network
        self._jobs: dict[str, JobObject] = {}
        self._procs: dict[str, asyncio.subprocess.Process] = {}
        self._is_windows = sys.platform == "win32"

    def supports_job_object(self) -> bool:
        return self._is_windows

    async def run(
        self, command: list[str], cwd: str | None = None,
        task_id: str = "", env: dict | None = None,
    ) -> ExecutorResult:
        if self._is_windows:
            return await self._run_windows(command, cwd, task_id, env)
        else:
            return await self._run_posix(command, cwd, task_id, env)

    async def _run_windows(
        self, command: list[str], cwd: str | None, task_id: str, env: dict | None
    ) -> ExecutorResult:
        """Windows: Job Object 隔离"""
        job = JobObject()
        if not job.create(self.limits):
            return ExecutorResult(False, reason="创建 Job Object 失败")
        self._jobs[task_id] = job
        start = time.time()

        # 在线程中执行阻塞的 CreateProcess + 通信
        result = await asyncio.to_thread(
            self._windows_execute, job, command, cwd or os.getcwd(), env
        )
        result.duration = time.time() - start
        self._jobs.pop(task_id, None)
        return result

    def _windows_execute(self, job: JobObject, command: list[str], cwd: str, env: dict | None):
        """阻塞执行：CreateProcess suspended → 分配 Job → 通信"""
        pi, (out_pipe, err_pipe) = _spawn_in_job(job, command, cwd)
        if pi is None:
            return ExecutorResult(False, reason="启动进程失败")

        start = time.time()
        exit_code = wintypes.DWORD(0)
        while True:
            if time.time() - start > self.limits.timeout:
                job.terminate_all()
                _kernel32.CloseHandle(pi.hProcess)
                return ExecutorResult(False, terminated=True,
                                      reason=f"超时，已终止进程树")
            _kernel32.GetExitCodeProcess(pi.hProcess, ctypes.byref(exit_code))
            if exit_code.value != 259:  # STILL_ACTIVE = 259
                break
            time.sleep(0.05)

        # 读取输出
        try:
            stdout = _read_pipe(out_pipe).decode("utf-8", errors="replace")
        except Exception:
            stdout = ""
        try:
            stderr = _read_pipe(err_pipe).decode("utf-8", errors="replace")
        except Exception:
            stderr = ""
        _kernel32.CloseHandle(pi.hProcess)
        _kernel32.CloseHandle(out_pipe)
        _kernel32.CloseHandle(err_pipe)

        return ExecutorResult(
            success=exit_code.value == 0,
            returncode=exit_code.value,
            stdout=stdout,
            stderr=stderr,
            duration=time.time() - start,
        )

    async def _run_posix(
        self, command: list[str], cwd: str | None, task_id: str, env: dict | None
    ) -> ExecutorResult:
        """POSIX: 子进程隔离（安全 kill，不用 killpg 避免误杀进程组）"""
        start = time.time()
        try:
            proc = await asyncio.create_subprocess_exec(
                *command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=cwd or os.getcwd(),
                env=env,
                start_new_session=True,
            )
        except FileNotFoundError:
            # 命令不存在 → 优雅失败（与 Windows 路径一致）
            return ExecutorResult(
                success=False, reason=f"命令不存在: {command[0]}",
                duration=time.time() - start,
            )
        self._procs[task_id] = proc
        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=self.limits.timeout
            )
            return ExecutorResult(
                success=(proc.returncode or 0) == 0,
                returncode=proc.returncode or 0,
                stdout=stdout.decode("utf-8", errors="replace") if stdout else "",
                stderr=stderr.decode("utf-8", errors="replace") if stderr else "",
                duration=time.time() - start,
            )
        except asyncio.TimeoutError:
            # 用 proc.kill()（仅杀该进程），避免 killpg 误杀 runner 进程组
            try:
                proc.kill()
            except Exception:
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=5)
            except Exception:
                pass
            return ExecutorResult(
                False, duration=time.time() - start, terminated=True,
                reason=f"超时，已终止进程",
            )
        finally:
            self._procs.pop(task_id, None)

    def cancel(self, task_id: str) -> bool:
        """取消任务（Windows 关 Job；POSIX 杀子进程）"""
        job = self._jobs.get(task_id)
        if job:
            job.terminate_all()
            self._jobs.pop(task_id, None)
            return True
        proc = self._procs.get(task_id)
        if proc:
            try:
                proc.kill()
            except Exception:
                pass
            self._procs.pop(task_id, None)
            return True
        return False

    def cleanup(self) -> None:
        for job in self._jobs.values():
            job.terminate_all()
        self._jobs.clear()
        for proc in self._procs.values():
            try:
                proc.kill()
            except Exception:
                pass
        self._procs.clear()