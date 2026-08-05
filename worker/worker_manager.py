"""Worker 管理器 — 注册、心跳、状态管理"""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any


@dataclass
class WorkerInfo:
    """Worker 注册信息"""
    id: str
    name: str
    worker_type: str = "local"  # local | remote
    hostname: str = ""
    platform: str = ""
    capabilities: list[str] = field(default_factory=list)
    executor_types: list[str] = field(default_factory=lambda: ["native"])
    max_concurrent: int = 3
    status: str = "offline"  # online | offline | busy | unhealthy
    version: str = "0.1.0"
    tags: dict = field(default_factory=dict)
    last_heartbeat: float = 0.0
    current_load: int = 0
    created_at: float = 0.0

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "type": self.worker_type,
            "hostname": self.hostname,
            "platform": self.platform,
            "capabilities": self.capabilities,
            "executors": self.executor_types,
            "max_concurrent": self.max_concurrent,
            "status": self.status,
            "version": self.version,
            "tags": self.tags,
            "last_heartbeat": self.last_heartbeat,
            "current_load": self.current_load,
        }

    @property
    def is_healthy(self) -> bool:
        now = time.time()
        return (now - self.last_heartbeat) < 30  # 30 秒心跳超时


@dataclass
class WorkerStats:
    """Worker 统计"""
    total: int = 0
    online: int = 0
    offline: int = 0
    busy: int = 0
    total_load: int = 0
    max_load: int = 0


class WorkerManager:
    """Worker 管理器 — 注册、心跳、状态"""

    def __init__(self, data_dir: str | None = None):
        self._data_dir = Path(data_dir or os.path.expanduser("~/.supervisor/v2/workers"))
        self._data_dir.mkdir(parents=True, exist_ok=True)
        self._workers: dict[str, WorkerInfo] = {}
        self._local_worker: WorkerInfo | None = None
        self._running = False
        self._heartbeat_task: asyncio.Task | None = None

    # ── 本地 Worker ──────────────────────────────

    def register_local(self, name: str = "local-0", capabilities: list[str] | None = None) -> WorkerInfo:
        """注册本地 Worker"""
        import platform
        worker_id = uuid.uuid4().hex[:12]
        info = WorkerInfo(
            id=worker_id,
            name=name,
            worker_type="local",
            hostname=platform.node(),
            platform=platform.system().lower(),
            capabilities=capabilities or ["general", "coding", "debug", "review"],
            status="online",
            last_heartbeat=time.time(),
            created_at=time.time(),
        )
        self._workers[worker_id] = info
        self._local_worker = info
        self._save_state()
        return info

    @property
    def local_worker(self) -> WorkerInfo | None:
        return self._local_worker

    # ── 心跳 ─────────────────────────────────────

    async def start_heartbeat(self, interval: float = 10.0) -> None:
        """启动心跳循环"""
        if self._running:
            return
        self._running = True
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop(interval))

    async def stop_heartbeat(self) -> None:
        """停止心跳循环"""
        self._running = False
        if self._heartbeat_task:
            self._heartbeat_task.cancel()
            self._heartbeat_task = None

    async def _heartbeat_loop(self, interval: float) -> None:
        """心跳循环"""
        while self._running:
            try:
                self._update_local_heartbeat()
                self._check_worker_health()
                self._save_state()
            except Exception as e:
                pass  # 日志会记录
            await asyncio.sleep(interval)

    def _update_local_heartbeat(self) -> None:
        """更新本地 Worker 心跳"""
        if self._local_worker:
            self._local_worker.last_heartbeat = time.time()
            self._local_worker.status = "online"

    def _check_worker_health(self) -> None:
        """检查所有 Worker 健康状态"""
        now = time.time()
        for worker in self._workers.values():
            if worker.worker_type == "remote":
                if now - worker.last_heartbeat > 60:
                    worker.status = "offline"
                elif now - worker.last_heartbeat > 30:
                    worker.status = "unhealthy"

    # ── 负载管理 ─────────────────────────────────

    def record_assignment(self, worker_id: str) -> bool:
        """记录任务分配"""
        worker = self._workers.get(worker_id)
        if not worker:
            return False
        worker.current_load += 1
        if worker.current_load >= worker.max_concurrent:
            worker.status = "busy"
        self._save_state()
        return True

    def record_completion(self, worker_id: str) -> bool:
        """记录任务完成"""
        worker = self._workers.get(worker_id)
        if not worker:
            return False
        worker.current_load = max(0, worker.current_load - 1)
        if worker.current_load < worker.max_concurrent:
            worker.status = "online"
        self._save_state()
        return True

    # ── 查询 ─────────────────────────────────────

    def get_worker(self, worker_id: str) -> WorkerInfo | None:
        return self._workers.get(worker_id)

    def list_workers(self) -> list[WorkerInfo]:
        return list(self._workers.values())

    def get_available_workers(self) -> list[WorkerInfo]:
        """获取可用的 Worker（online 且未满载）"""
        return [
            w for w in self._workers.values()
            if w.status == "online" and w.current_load < w.max_concurrent
        ]

    # ── 统计 ─────────────────────────────────────

    def get_stats(self) -> WorkerStats:
        stats = WorkerStats()
        workers = self.list_workers()
        stats.total = len(workers)
        for w in workers:
            if w.status == "online":
                stats.online += 1
            elif w.status == "offline":
                stats.offline += 1
            elif w.status == "busy":
                stats.busy += 1
            stats.total_load += w.current_load
            stats.max_load += w.max_concurrent
        return stats

    # ── 持久化 ───────────────────────────────────

    def _save_state(self) -> None:
        """保存 Worker 状态到磁盘"""
        state_file = self._data_dir / "workers.json"
        data = {
            "workers": [w.to_dict() for w in self._workers.values()],
            "updated_at": time.time(),
        }
        with open(state_file, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def load_state(self) -> None:
        """从磁盘加载 Worker 状态"""
        state_file = self._data_dir / "workers.json"
        if not state_file.exists():
            return
        try:
            with open(state_file, "r") as f:
                data = json.load(f)
            for wd in data.get("workers", []):
                worker = WorkerInfo(
                    id=wd["id"],
                    name=wd["name"],
                    worker_type=wd.get("type", "local"),
                    hostname=wd.get("hostname", ""),
                    platform=wd.get("platform", ""),
                    capabilities=wd.get("capabilities", []),
                    executor_types=wd.get("executors", ["native"]),
                    max_concurrent=wd.get("max_concurrent", 3),
                    status=wd.get("status", "offline"),
                    version=wd.get("version", "0.1.0"),
                    tags=wd.get("tags", {}),
                    last_heartbeat=wd.get("last_heartbeat", 0.0),
                    current_load=wd.get("current_load", 0),
                    created_at=wd.get("created_at", 0.0),
                )
                self._workers[worker.id] = worker
                if worker.worker_type == "local":
                    self._local_worker = worker
        except Exception:
            pass