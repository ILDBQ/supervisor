"""v2 状态机 — Task / Step / Attempt 状态转换与不变量"""

from __future__ import annotations

from enum import Enum
from typing import Any


class TaskStatus(str, Enum):
    """Task 生命周期状态"""
    DRAFT = "draft"
    PLANNING = "planning"
    READY = "ready"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    BLOCKED = "blocked"
    VERIFYING = "verifying"
    READY_FOR_REVIEW = "ready_for_review"
    REVISION_REQUESTED = "revision_requested"
    ACCEPTED = "accepted"
    FAILED = "failed"
    CANCELLED = "cancelled"


class StepStatus(str, Enum):
    """Step 生命周期状态"""
    QUEUED = "queued"
    LEASED = "leased"
    STARTING = "starting"
    RUNNING = "running"
    PAUSED = "paused"
    RETRYING = "retrying"
    ESCALATING = "escalating"
    AWAITING_APPROVAL = "awaiting_approval"
    VERIFYING = "verifying"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class AttemptStatus(str, Enum):
    """Attempt 生命周期状态"""
    PENDING = "pending"
    LEASED = "leased"
    STARTING = "starting"
    RUNNING = "running"
    PAUSED = "paused"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


# ── Task 状态转换表 ─────────────────────────────

_TRANSITIONS_TASK: dict[TaskStatus, set[TaskStatus]] = {
    TaskStatus.DRAFT:                {TaskStatus.PLANNING, TaskStatus.CANCELLED},
    TaskStatus.PLANNING:             {TaskStatus.READY, TaskStatus.CANCELLED},
    TaskStatus.READY:                {TaskStatus.RUNNING, TaskStatus.CANCELLED},
    TaskStatus.RUNNING:              {TaskStatus.VERIFYING, TaskStatus.AWAITING_APPROVAL,
                                      TaskStatus.BLOCKED, TaskStatus.FAILED,
                                      TaskStatus.CANCELLED},
    TaskStatus.AWAITING_APPROVAL:    {TaskStatus.RUNNING, TaskStatus.BLOCKED, TaskStatus.CANCELLED},
    TaskStatus.BLOCKED:              {TaskStatus.AWAITING_APPROVAL, TaskStatus.CANCELLED},
    TaskStatus.VERIFYING:            {TaskStatus.READY_FOR_REVIEW, TaskStatus.REVISION_REQUESTED,
                                      TaskStatus.FAILED, TaskStatus.CANCELLED},
    TaskStatus.READY_FOR_REVIEW:     {TaskStatus.ACCEPTED, TaskStatus.REVISION_REQUESTED,
                                      TaskStatus.CANCELLED},
    TaskStatus.REVISION_REQUESTED:   {TaskStatus.PLANNING, TaskStatus.CANCELLED},
    TaskStatus.ACCEPTED:             set(),
    TaskStatus.FAILED:               set(),
    TaskStatus.CANCELLED:            set(),
}


# ── Step 状态转换表 ─────────────────────────────

_TRANSITIONS_STEP: dict[StepStatus, set[StepStatus]] = {
    StepStatus.QUEUED:              {StepStatus.LEASED, StepStatus.CANCELLED},
    StepStatus.LEASED:              {StepStatus.STARTING, StepStatus.QUEUED, StepStatus.CANCELLED},
    StepStatus.STARTING:            {StepStatus.RUNNING, StepStatus.FAILED, StepStatus.CANCELLED},
    StepStatus.RUNNING:             {StepStatus.VERIFYING, StepStatus.PAUSED,
                                     StepStatus.RETRYING, StepStatus.ESCALATING,
                                     StepStatus.AWAITING_APPROVAL,
                                     StepStatus.FAILED, StepStatus.CANCELLED},
    StepStatus.PAUSED:              {StepStatus.RUNNING, StepStatus.CANCELLED},
    StepStatus.RETRYING:            {StepStatus.QUEUED, StepStatus.CANCELLED},
    StepStatus.ESCALATING:          {StepStatus.QUEUED, StepStatus.CANCELLED},
    StepStatus.AWAITING_APPROVAL:   {StepStatus.RUNNING, StepStatus.CANCELLED},
    StepStatus.VERIFYING:           {StepStatus.SUCCEEDED, StepStatus.FAILED, StepStatus.CANCELLED},
    StepStatus.SUCCEEDED:           set(),
    StepStatus.FAILED:              set(),
    StepStatus.CANCELLED:           set(),
}


# ── Attempt 状态转换表 ──────────────────────────

_TRANSITIONS_ATTEMPT: dict[AttemptStatus, set[AttemptStatus]] = {
    AttemptStatus.PENDING:    {AttemptStatus.LEASED, AttemptStatus.CANCELLED},
    AttemptStatus.LEASED:     {AttemptStatus.STARTING, AttemptStatus.CANCELLED},
    AttemptStatus.STARTING:   {AttemptStatus.RUNNING, AttemptStatus.FAILED, AttemptStatus.CANCELLED},
    AttemptStatus.RUNNING:    {AttemptStatus.PAUSED, AttemptStatus.SUCCEEDED,
                               AttemptStatus.FAILED, AttemptStatus.CANCELLED},
    AttemptStatus.PAUSED:     {AttemptStatus.RUNNING, AttemptStatus.CANCELLED},
    AttemptStatus.SUCCEEDED:  set(),
    AttemptStatus.FAILED:     set(),
    AttemptStatus.CANCELLED:  set(),
}


# ── 转换函数 ────────────────────────────────────

class TransitionError(ValueError):
    """非法状态转换"""
    def __init__(self, entity_type: str, entity_id: str, from_status: Any, to_status: Any):
        self.entity_type = entity_type
        self.entity_id = entity_id
        self.from_status = from_status
        self.to_status = to_status
        super().__init__(
            f"非法状态转换: {entity_type}({entity_id}) "
            f"{from_status} → {to_status}"
        )


def can_transition_task(from_status: TaskStatus, to_status: TaskStatus) -> bool:
    """检查 Task 状态转换是否合法"""
    allowed = _TRANSITIONS_TASK.get(from_status, set())
    return to_status in allowed


def can_transition_step(from_status: StepStatus, to_status: StepStatus) -> bool:
    """检查 Step 状态转换是否合法"""
    allowed = _TRANSITIONS_STEP.get(from_status, set())
    return to_status in allowed


def can_transition_attempt(from_status: AttemptStatus, to_status: AttemptStatus) -> bool:
    """检查 Attempt 状态转换是否合法"""
    allowed = _TRANSITIONS_ATTEMPT.get(from_status, set())
    return to_status in allowed


def validate_transition(
    entity_type: str,
    entity_id: str,
    from_status: Any,
    to_status: Any,
    can_transition_fn: Any,
) -> None:
    """验证状态转换，非法时抛出 TransitionError"""
    if not can_transition_fn(from_status, to_status):
        raise TransitionError(entity_type, entity_id, from_status, to_status)


# ── 状态不变量 ──────────────────────────────────

# 不变量 1: 终态列表
TERMINAL_TASK_STATUSES = {TaskStatus.ACCEPTED, TaskStatus.FAILED, TaskStatus.CANCELLED}
TERMINAL_STEP_STATUSES = {StepStatus.SUCCEEDED, StepStatus.FAILED, StepStatus.CANCELLED}
TERMINAL_ATTEMPT_STATUSES = {AttemptStatus.SUCCEEDED, AttemptStatus.FAILED, AttemptStatus.CANCELLED}

# 不变量 2: 非终态列表（可继续转换）
NON_TERMINAL_TASK_STATUSES = set(TaskStatus) - TERMINAL_TASK_STATUSES
NON_TERMINAL_STEP_STATUSES = set(StepStatus) - TERMINAL_STEP_STATUSES
NON_TERMINAL_ATTEMPT_STATUSES = set(AttemptStatus) - TERMINAL_ATTEMPT_STATUSES


def is_terminal(status: Any) -> bool:
    """检查是否为终态"""
    if isinstance(status, TaskStatus):
        return status in TERMINAL_TASK_STATUSES
    if isinstance(status, StepStatus):
        return status in TERMINAL_STEP_STATUSES
    if isinstance(status, AttemptStatus):
        return status in TERMINAL_ATTEMPT_STATUSES
    return False


# ── 摘要 ────────────────────────────────────────

def summarize_transitions() -> dict:
    """返回所有状态转换表（用于展示和调试）"""
    def _fmt(table: dict) -> list[dict]:
        rows = []
        for from_status, to_set in table.items():
            rows.append({
                "from": from_status.value,
                "to": sorted(s.value for s in to_set),
            })
        return rows

    return {
        "task": _fmt(_TRANSITIONS_TASK),
        "step": _fmt(_TRANSITIONS_STEP),
        "attempt": _fmt(_TRANSITIONS_ATTEMPT),
    }