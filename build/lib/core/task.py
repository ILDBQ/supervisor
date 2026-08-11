"""Task 数据模型 & 状态机 — 任务生命周期管理"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from uuid import uuid4


class TaskStatus(str, Enum):
    """任务状态枚举"""
    PENDING = "pending"
    ASSIGNED = "assigned"
    RUNNING = "running"
    REVIEWING = "reviewing"
    APPROVED = "approved"
    REJECTED = "rejected"
    COMPLETED = "completed"
    FAILED = "failed"
    DIAGNOSING = "diagnosing"
    RETRYING = "retrying"
    ESCALATED = "escalated"
    AWAITING_USER = "awaiting_user"
    CANCELLED = "cancelled"

    def __str__(self) -> str:
        return self.value


# 合法的状态转换表
_TRANSITIONS: dict[TaskStatus, set[TaskStatus]] = {
    TaskStatus.PENDING:      {TaskStatus.ASSIGNED, TaskStatus.CANCELLED},
    TaskStatus.ASSIGNED:     {TaskStatus.RUNNING, TaskStatus.FAILED, TaskStatus.CANCELLED},
    TaskStatus.RUNNING:      {TaskStatus.REVIEWING, TaskStatus.FAILED, TaskStatus.CANCELLED},
    TaskStatus.REVIEWING:    {TaskStatus.APPROVED, TaskStatus.REJECTED, TaskStatus.FAILED, TaskStatus.AWAITING_USER, TaskStatus.CANCELLED},
    TaskStatus.APPROVED:     {TaskStatus.COMPLETED, TaskStatus.FAILED},
    TaskStatus.REJECTED:     {TaskStatus.PENDING, TaskStatus.CANCELLED},
    TaskStatus.FAILED:       {TaskStatus.DIAGNOSING, TaskStatus.ESCALATED, TaskStatus.AWAITING_USER, TaskStatus.CANCELLED, TaskStatus.FAILED},
    TaskStatus.DIAGNOSING:   {TaskStatus.RETRYING, TaskStatus.ESCALATED, TaskStatus.AWAITING_USER, TaskStatus.CANCELLED},
    TaskStatus.RETRYING:     {TaskStatus.ASSIGNED, TaskStatus.FAILED, TaskStatus.CANCELLED},
    TaskStatus.ESCALATED:    {TaskStatus.ASSIGNED, TaskStatus.FAILED, TaskStatus.AWAITING_USER, TaskStatus.CANCELLED},
    TaskStatus.AWAITING_USER:{TaskStatus.ASSIGNED, TaskStatus.PENDING, TaskStatus.CANCELLED, TaskStatus.APPROVED, TaskStatus.REJECTED},
    TaskStatus.COMPLETED:    set(),
    TaskStatus.CANCELLED:    set(),
}


def can_transition(from_status: TaskStatus, to_status: TaskStatus) -> bool:
    """检查状态转换是否合法"""
    return to_status in _TRANSITIONS.get(from_status, set())


@dataclass
class Task:
    """任务单元"""
    prompt: str
    description: str = ""
    id: str = field(default_factory=lambda: uuid4().hex[:8])
    status: TaskStatus = TaskStatus.PENDING
    agent: str | None = None
    result: str | None = None
    error: str | None = None
    retry_count: int = 0
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)
    metadata: dict = field(default_factory=dict)

    def transition(self, to: TaskStatus) -> None:
        """安全转换状态"""
        if not can_transition(self.status, to):
            raise ValueError(
                f"非法状态转换: {self.status} → {to} "
                f"(任务: {self.id})"
            )
        self.status = to
        self.updated_at = datetime.now()

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "prompt": self.prompt,
            "description": self.description,
            "status": str(self.status),
            "agent": self.agent,
            "result": self.result,
            "error": self.error,
            "retry_count": self.retry_count,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "metadata": self.metadata,
        }

    def __repr__(self) -> str:
        return f"Task(id={self.id}, status={self.status}, agent={self.agent})"