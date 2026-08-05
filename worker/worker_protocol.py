"""Worker 协议 — 租约管理、事件上报、通信契约"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable


@dataclass
class Lease:
    """Step 租约"""
    id: str
    step_id: str
    attempt_id: str
    worker_id: str
    generation: int
    status: str = "active"  # active | expired | released
    created_at: float = 0.0
    expires_at: float = 0.0
    renewed_at: float = 0.0

    @property
    def is_expired(self) -> bool:
        return time.time() > self.expires_at

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "step_id": self.step_id,
            "attempt_id": self.attempt_id,
            "worker_id": self.worker_id,
            "generation": self.generation,
            "status": self.status,
            "expires_at": self.expires_at,
        }


@dataclass
class FencingToken:
    """Fencing Token — 防止网络分区后旧 Worker 继续执行"""
    generation: int
    worker_id: str
    timestamp: float
    signature: str = ""

    def is_valid(self, current_generation: int) -> bool:
        if current_generation == 0:
            return True
        return self.generation >= current_generation and not self.is_expired

    @property
    def is_expired(self) -> bool:
        return time.time() - self.timestamp > 60


class LeaseManager:
    """租约管理器 — 租约创建、续约、过期检测"""

    def __init__(self, lease_ttl: float = 60.0):
        self._leases: dict[str, Lease] = {}
        self._lease_ttl = lease_ttl
        self._generation = 0
        self._current_token: FencingToken | None = None

    def create_lease(
        self, step_id: str, attempt_id: str, worker_id: str
    ) -> tuple[Lease, FencingToken]:
        """创建租约"""
        now = time.time()
        self._generation += 1

        lease = Lease(
            id=uuid.uuid4().hex[:12],
            step_id=step_id,
            attempt_id=attempt_id,
            worker_id=worker_id,
            generation=self._generation,
            status="active",
            created_at=now,
            expires_at=now + self._lease_ttl,
            renewed_at=now,
        )
        self._leases[lease.id] = lease

        token = FencingToken(
            generation=self._generation,
            worker_id=worker_id,
            timestamp=now,
        )
        self._current_token = token

        return lease, token

    def renew_lease(self, lease_id: str) -> bool:
        """续约"""
        lease = self._leases.get(lease_id)
        if not lease or lease.status != "active":
            return False
        if lease.is_expired:
            lease.status = "expired"
            return False
        now = time.time()
        lease.expires_at = now + self._lease_ttl
        lease.renewed_at = now
        return True

    def release_lease(self, lease_id: str) -> bool:
        """释放租约"""
        lease = self._leases.get(lease_id)
        if not lease:
            return False
        lease.status = "released"
        return True

    def get_lease(self, lease_id: str) -> Lease | None:
        return self._leases.get(lease_id)

    def get_active_leases(self) -> list[Lease]:
        return [l for l in self._leases.values() if l.status == "active"]

    def expire_stale_leases(self) -> list[Lease]:
        """过期所有超时租约"""
        expired = []
        for lease in self._leases.values():
            if lease.status == "active" and lease.is_expired:
                lease.status = "expired"
                expired.append(lease)
        return expired

    @property
    def current_token(self) -> FencingToken | None:
        return self._current_token

    @property
    def generation(self) -> int:
        return self._generation