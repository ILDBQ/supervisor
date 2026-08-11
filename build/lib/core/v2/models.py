"""v2 领域模型 — Task / Plan / Step / Attempt / Event / 等"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import uuid4

from core.v2.state_machine import (
    TaskStatus, StepStatus, AttemptStatus,
    validate_transition, can_transition_task, can_transition_step,
    can_transition_attempt, is_terminal,
)


def _now() -> datetime:
    return datetime.now()


def _new_id() -> str:
    return uuid4().hex


# ── Task ────────────────────────────────────────

@dataclass
class Task:
    id: str = field(default_factory=_new_id)
    title: str = ""
    goal: str = ""
    constraints: dict = field(default_factory=dict)
    status: TaskStatus = TaskStatus.DRAFT
    plan_id: str | None = None
    metadata: dict = field(default_factory=dict)
    created_at: datetime = field(default_factory=_now)
    updated_at: datetime = field(default_factory=_now)

    def transition(self, to: TaskStatus) -> None:
        validate_transition("Task", self.id, self.status, to, can_transition_task)
        self.status = to
        self.updated_at = _now()

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "goal": self.goal,
            "status": self.status.value,
            "plan_id": self.plan_id,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }

    def __repr__(self) -> str:
        return f"<Task id={self.id[:8]} status={self.status.value}>"


# ── Plan ────────────────────────────────────────

@dataclass
class Plan:
    id: str = field(default_factory=_new_id)
    task_id: str = ""
    version: int = 1
    status: str = "draft"  # draft | active | superseded | cancelled
    steps: list = field(default_factory=list)
    rationale: str = ""
    created_at: datetime = field(default_factory=_now)
    superseded_at: datetime | None = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "task_id": self.task_id,
            "version": self.version,
            "status": self.status,
            "steps": [s.to_dict() if hasattr(s, 'to_dict') else s for s in self.steps],
            "created_at": self.created_at.isoformat(),
        }

    def __repr__(self) -> str:
        return f"<Plan id={self.id[:8]} v{self.version} steps={len(self.steps)}>"


# ── Step ────────────────────────────────────────

@dataclass
class Step:
    id: str = field(default_factory=_new_id)
    plan_id: str = ""
    label: str = ""
    goal: str = ""
    depends_on: list[str] = field(default_factory=list)
    required_capabilities: list[str] = field(default_factory=list)
    status: StepStatus = StepStatus.QUEUED
    max_attempts: int = 3
    timeout: int = 600
    acceptance: list[str] = field(default_factory=list)
    retry_strategy: str = "SAME_ARGS"
    attempt_sequence: int = 0
    created_at: datetime = field(default_factory=_now)
    updated_at: datetime = field(default_factory=_now)

    def transition(self, to: StepStatus) -> None:
        validate_transition("Step", self.id, self.status, to, can_transition_step)
        self.status = to
        self.updated_at = _now()

    def next_attempt_sequence(self) -> int:
        self.attempt_sequence += 1
        return self.attempt_sequence

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "plan_id": self.plan_id,
            "label": self.label,
            "goal": self.goal,
            "depends_on": self.depends_on,
            "status": self.status.value,
            "max_attempts": self.max_attempts,
            "timeout": self.timeout,
            "attempt_sequence": self.attempt_sequence,
        }

    def __repr__(self) -> str:
        return f"<Step id={self.id[:8]} label={self.label} status={self.status.value}>"


# ── Attempt ─────────────────────────────────────

@dataclass
class Attempt:
    id: str = field(default_factory=_new_id)
    step_id: str = ""
    sequence: int = 1
    worker_id: str = ""
    agent_profile: str = ""
    status: AttemptStatus = AttemptStatus.PENDING
    events: list = field(default_factory=list)
    commands: list[str] = field(default_factory=list)
    files_modified: list[str] = field(default_factory=list)
    duration: float = 0.0
    error: str = ""
    error_category: str = ""
    is_recoverable: bool = True
    lease_id: str = ""
    lease_expires: datetime | None = None
    fencing_token: int = 0
    event_sequence: int = 0
    created_at: datetime = field(default_factory=_now)
    updated_at: datetime = field(default_factory=_now)

    def transition(self, to: AttemptStatus) -> None:
        validate_transition("Attempt", self.id, self.status, to, can_transition_attempt)
        self.status = to
        self.updated_at = _now()

    def next_event_sequence(self) -> int:
        self.event_sequence += 1
        return self.event_sequence

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "step_id": self.step_id,
            "sequence": self.sequence,
            "worker_id": self.worker_id,
            "agent_profile": self.agent_profile,
            "status": self.status.value,
            "duration": self.duration,
            "error": self.error,
            "error_category": self.error_category,
            "is_recoverable": self.is_recoverable,
            "fencing_token": self.fencing_token,
            "event_sequence": self.event_sequence,
        }

    def __repr__(self) -> str:
        return f"<Attempt id={self.id[:8]} seq={self.sequence} status={self.status.value}>"


# ── Event ───────────────────────────────────────

@dataclass
class Event:
    id: str = field(default_factory=_new_id)
    attempt_id: str = ""
    sequence: int = 1
    event_type: str = ""
    timestamp: datetime = field(default_factory=_now)
    data: dict = field(default_factory=dict)
    source: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "attempt_id": self.attempt_id,
            "sequence": self.sequence,
            "event_type": self.event_type,
            "timestamp": self.timestamp.isoformat(),
            "data": self.data,
            "source": self.source,
        }

    def __repr__(self) -> str:
        return f"<Event #{self.sequence} type={self.event_type} attempt={self.attempt_id[:8]}>"


# ── 不变量检查 ──────────────────────────────────

def check_invariants(task: Task | None = None, steps: list[Step] | None = None) -> list[str]:
    """检查状态不变量，返回违反列表"""
    violations = []

    if steps:
        # 不变量 3: 同一 Step 同一时间只能有一个 RUNNING 或 PAUSED 的 Attempt
        # （此检查在调度层执行）

        # 不变量 2: 所有前置 Step 必须 SUCCEEDED 后，当前 Step 才能从 QUEUED 离开
        step_map = {s.id: s for s in steps}
        for s in steps:
            if s.status != StepStatus.QUEUED and s.depends_on:
                for dep_id in s.depends_on:
                    dep = step_map.get(dep_id)
                    if dep and dep.status != StepStatus.SUCCEEDED:
                        violations.append(
                            f"Step {s.id[:8]} 依赖 {dep_id[:8]} "
                            f"但后者状态为 {dep.status.value}，不是 SUCCEEDED"
                        )

    if task:
        # 不变量 1: 终态不可再转换
        if is_terminal(task.status):
            violations.append(f"Task {task.id[:8]} 已处于终态 {task.status.value}")

    return violations