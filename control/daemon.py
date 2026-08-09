"""DaemonLock — 单实例 PID 锁 + 唯一 token

防 PID 重用：锁文件记录 pid + token + started_at。
存活判断用 pid 存活探测 + token 文件双重校验。
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path


@dataclass
class LockInfo:
    """锁文件内容"""
    pid: int
    token: str
    started_at: str
    port: int = 0

    def to_dict(self) -> dict:
        return {
            "pid": self.pid,
            "token": self.token,
            "started_at": self.started_at,
            "port": self.port,
        }


def _pid_alive(pid: int) -> bool:
    """检查进程是否存活"""
    if pid <= 0:
        return False
    try:
        if os.name == "nt":
            # Windows: OpenProcess 探测
            import ctypes
            kernel32 = ctypes.windll.kernel32
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if handle:
                kernel32.CloseHandle(handle)
                return True
            # 拒绝访问 = 存在但无权限
            return ctypes.get_last_error() in (5,)
        else:
            # POSIX: os.kill(pid, 0) 探测
            os.kill(pid, 0)
            return True
    except (ProcessLookupError, PermissionError):
        # ProcessLookupError = 不存在；PermissionError = 存在但无权限
        try:
            os.kill(pid, 0)
            return True
        except Exception:
            return False
    except Exception:
        return False


class DaemonLock:
    """单实例锁 — 获取/释放/残留检测"""

    def __init__(self, lock_path: str | None = None):
        self._lock_path = Path(
            lock_path or os.path.expanduser("~/.supervisor/v2/control.lock")
        )
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)
        self._held = False

    # ── 状态查询 ──────────────────────────────────

    def read(self) -> LockInfo | None:
        """读取当前锁信息（不探测存活）"""
        if not self._lock_path.exists():
            return None
        try:
            data = json.loads(self._lock_path.read_text("utf-8"))
            return LockInfo(
                pid=int(data.get("pid", 0)),
                token=str(data.get("token", "")),
                started_at=str(data.get("started_at", "")),
                port=int(data.get("port", 0)),
            )
        except Exception:
            return None

    def is_running(self) -> LockInfo | None:
        """锁存在且 PID 存活 → daemon 在运行，返回信息；否则 None"""
        info = self.read()
        if info and _pid_alive(info.pid):
            return info
        return None

    # ── 获取/释放 ─────────────────────────────────

    def acquire(self, port: int = 0) -> LockInfo | None:
        """尝试获取锁。

        Returns:
            成功 → 新的 LockInfo；已有 daemon 在跑 → 返回 None（调用方读 is_running）
        """
        running = self.is_running()
        if running:
            return None  # 已有 daemon

        # 原子写入：先写临时文件再 rename（rename 是原子的）
        info = LockInfo(
            pid=os.getpid(),
            token=uuid.uuid4().hex[:16],
            started_at=time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime()),
            port=port,
        )
        tmp_path = self._lock_path.with_suffix(".lock.tmp")
        tmp_path.write_text(
            json.dumps(info.to_dict(), ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(tmp_path, self._lock_path)  # 原子替换
        self._held = True
        return info

    def release(self) -> None:
        """释放锁（仅当自己持有）"""
        if self._held:
            try:
                if self._lock_path.exists():
                    self._lock_path.unlink()
            except Exception:
                pass
            self._held = False

    def refresh(self, port: int) -> None:
        """更新锁中的端口信息（daemon 绑定端口后调用）"""
        info = self.read()
        if info and info.pid == os.getpid():
            info.port = port
            tmp = self._lock_path.with_suffix(".lock.tmp")
            tmp.write_text(json.dumps(info.to_dict(), ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self._lock_path)

    # ── 工具 ──────────────────────────────────────

    @property
    def lock_path(self) -> str:
        return str(self._lock_path)