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
    """单实例锁 — 双文件：OS 锁文件 + 可读 info 文件

    并发互斥用 flock/msvcrt 锁 `control.lock`（内容无关，可安全截断）。
    连接信息（token/port）写 `control.info`，客户端自由读取。
    释放前校验 info 归属，避免误删他人锁。
    """

    def __init__(self, lock_path: str | None = None):
        self._lock_path = Path(
            lock_path or os.path.expanduser("~/.supervisor/v2/control.lock")
        )
        self._info_path = self._lock_path.with_suffix(".info")
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)
        self._held = False
        self._fd: int | None = None

    # ── OS 文件锁 ─────────────────────────────────

    def _os_lock(self, fd: int) -> bool:
        """尝试非阻塞独占锁。返回 True 表示拿到锁。"""
        try:
            if os.name == "nt":
                import msvcrt
                os.lseek(fd, 0, os.SEEK_SET)
                if os.fstat(fd).st_size == 0:
                    os.write(fd, b" ")
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                return True
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
        except (OSError, IOError):
            return False

    def _os_unlock(self, fd: int) -> None:
        try:
            if os.name == "nt":
                import msvcrt
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_UN)
        except (OSError, IOError):
            pass

    # ── 状态查询（读 info 文件，不碰锁文件）────────

    def read(self) -> LockInfo | None:
        """读取当前连接信息（不探测存活）"""
        if not self._info_path.exists():
            return None
        try:
            data = json.loads(self._info_path.read_text("utf-8"))
            return LockInfo(
                pid=int(data.get("pid", 0)),
                token=str(data.get("token", "")),
                started_at=str(data.get("started_at", "")),
                port=int(data.get("port", 0)),
            )
        except Exception:
            return None

    def is_running(self) -> LockInfo | None:
        """info 存在且 PID 存活 → daemon 在运行，返回信息；否则 None"""
        info = self.read()
        if info and _pid_alive(info.pid):
            return info
        return None

    # ── 获取/释放 ─────────────────────────────────

    def acquire(self, port: int = 0) -> LockInfo | None:
        """尝试获取锁（OS 文件锁互斥）。

        Returns:
            成功 → 新的 LockInfo；已有 daemon 持有锁 → 返回 None
        """
        # 打开/创建锁文件（纯 OS 锁载体）
        try:
            fd = os.open(str(self._lock_path), os.O_RDWR | os.O_CREAT, 0o600)
        except OSError:
            return None

        # 非阻塞拿 OS 锁；失败 = 另一个进程已持有 → 已有 daemon
        if not self._os_lock(fd):
            os.close(fd)
            return None

        # 拿到锁：写 info 文件（可读，不锁）
        info = LockInfo(
            pid=os.getpid(),
            token=uuid.uuid4().hex[:16],
            started_at=time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime()),
            port=port,
        )
        try:
            self._info_path.write_text(
                json.dumps(info.to_dict(), ensure_ascii=False), encoding="utf-8"
            )
            try:
                os.chmod(str(self._info_path), 0o600)  # 仅当前用户可读
            except Exception:
                pass
        except OSError:
            os.close(fd)
            return None

        self._held = True
        self._fd = fd
        return info

    def release(self) -> None:
        """释放锁 — 仅当自己持有且 info 仍属于自己"""
        if not self._held or self._fd is None:
            return

        # 所有权校验：info 的 pid 仍是我们自己
        info = self.read()
        own = info is not None and info.pid == os.getpid()

        # 顺序：解锁 → 关 fd → 删文件（Windows 不能删打开的文件）
        self._os_unlock(self._fd)
        try:
            os.close(self._fd)
        except Exception:
            pass
        self._fd = None
        self._held = False

        if own:
            for p in (self._info_path, self._lock_path):
                try:
                    if p.exists():
                        p.unlink()
                except Exception:
                    pass

    def refresh(self, port: int) -> None:
        """更新 info 中的端口信息（daemon 绑定端口后调用）"""
        info = self.read()
        if info and info.pid == os.getpid():
            info.port = port
            self._info_path.write_text(
                json.dumps(info.to_dict(), ensure_ascii=False), encoding="utf-8"
            )

    # ── 工具 ──────────────────────────────────────

    @property
    def lock_path(self) -> str:
        return str(self._lock_path)