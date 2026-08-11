"""审批流程 — 暂停 + 授权 + 恢复"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable


class ApprovalDecision(str, Enum):
    """审批决策"""
    APPROVED = "approved"
    REJECTED = "rejected"
    DEFERRED = "deferred"


class ApprovalStatus(str, Enum):
    """审批状态"""
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"


@dataclass
class ApprovalRequest:
    """审批请求"""
    id: str = ""
    attempt_id: str = ""
    action: str = ""
    target: str = ""
    risk_level: str = ""
    context: str = ""
    status: ApprovalStatus = ApprovalStatus.PENDING
    decision: ApprovalDecision = ApprovalDecision.DEFERRED
    created_at: float = 0.0
    resolved_at: float = 0.0
    callback: Callable | None = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "attempt_id": self.attempt_id,
            "action": self.action,
            "target": self.target,
            "risk_level": self.risk_level,
            "context": self.context,
            "status": self.status.value,
            "decision": self.decision.value,
            "created_at": self.created_at,
        }


class ApprovalManager:
    """审批管理器 — 管理待审批请求"""

    def __init__(self):
        self._requests: dict[str, ApprovalRequest] = {}
        self._pending: asyncio.Event | None = None

    def create_request(
        self,
        attempt_id: str,
        action: str,
        target: str,
        risk_level: str,
        context: str = "",
    ) -> ApprovalRequest:
        """创建审批请求"""
        import uuid
        req = ApprovalRequest(
            id=uuid.uuid4().hex[:12],
            attempt_id=attempt_id,
            action=action,
            target=target,
            risk_level=risk_level,
            context=context,
            status=ApprovalStatus.PENDING,
            created_at=time.time(),
        )
        self._requests[req.id] = req
        self._pending = asyncio.Event()
        return req

    def get_request(self, req_id: str) -> ApprovalRequest | None:
        return self._requests.get(req_id)

    def get_pending_requests(self) -> list[ApprovalRequest]:
        return [r for r in self._requests.values() if r.status == ApprovalStatus.PENDING]

    async def wait_for_decision(self, req_id: str, timeout: float = 300) -> ApprovalRequest:
        """等待用户决策"""
        req = self._requests.get(req_id)
        if not req:
            raise ValueError(f"审批请求不存在: {req_id}")

        # 等待 decision 改变
        deadline = time.time() + timeout
        while time.time() < deadline:
            if req.status != ApprovalStatus.PENDING:
                return req
            await asyncio.sleep(0.5)

        # 超时
        req.status = ApprovalStatus.EXPIRED
        return req

    def resolve(self, req_id: str, decision: ApprovalDecision) -> bool:
        """解决审批请求"""
        req = self._requests.get(req_id)
        if not req:
            return False
        if req.status != ApprovalStatus.PENDING:
            return False

        req.status = ApprovalStatus.APPROVED if decision == ApprovalDecision.APPROVED else ApprovalStatus.REJECTED
        req.decision = decision
        req.resolved_at = time.time()
        return True

    def pending_count(self) -> int:
        return len(self.get_pending_requests())