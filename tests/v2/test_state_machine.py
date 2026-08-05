"""测试 v2 状态机 — Task / Step / Attempt 状态转换"""

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest
from core.v2.state_machine import (
    TaskStatus, StepStatus, AttemptStatus,
    can_transition_task, can_transition_step, can_transition_attempt,
    validate_transition, TransitionError, is_terminal,
    summarize_transitions,
)


# ═══════════════════════════════════════════════════
# Task 状态机
# ═══════════════════════════════════════════════════

class TestTaskStatusTransitions:
    def test_full_lifecycle(self):
        """测试 Task 完整生命周期"""
        s = TaskStatus.DRAFT
        for next_s in [TaskStatus.PLANNING, TaskStatus.READY, TaskStatus.RUNNING,
                       TaskStatus.VERIFYING, TaskStatus.READY_FOR_REVIEW,
                       TaskStatus.ACCEPTED]:
            assert can_transition_task(s, next_s), f"{s} → {next_s}"
            s = next_s
        assert is_terminal(s)

    def test_revision_cycle(self):
        """测试修订循环"""
        s = TaskStatus.READY_FOR_REVIEW
        assert can_transition_task(s, TaskStatus.REVISION_REQUESTED)
        s = TaskStatus.REVISION_REQUESTED
        assert can_transition_task(s, TaskStatus.PLANNING)
        s = TaskStatus.PLANNING
        assert can_transition_task(s, TaskStatus.READY)
        s = TaskStatus.READY
        assert can_transition_task(s, TaskStatus.RUNNING)

    def test_approval_flow(self):
        """测试审批流程"""
        s = TaskStatus.RUNNING
        assert can_transition_task(s, TaskStatus.AWAITING_APPROVAL)
        s = TaskStatus.AWAITING_APPROVAL
        assert can_transition_task(s, TaskStatus.RUNNING)
        assert can_transition_task(s, TaskStatus.BLOCKED)
        assert can_transition_task(s, TaskStatus.CANCELLED)

    def test_cancel_from_any_non_terminal(self):
        """测试从非终态取消"""
        non_terminal = [s for s in TaskStatus if s not in (TaskStatus.ACCEPTED, TaskStatus.FAILED, TaskStatus.CANCELLED)]
        for s in non_terminal:
            assert can_transition_task(s, TaskStatus.CANCELLED), f"不能从 {s} 取消"

    def test_cannot_transition_from_terminal(self):
        """终态不能转换"""
        for s in [TaskStatus.ACCEPTED, TaskStatus.FAILED, TaskStatus.CANCELLED]:
            for target in TaskStatus:
                if target != s:
                    assert not can_transition_task(s, target), f"{s} → {target} 不应该允许"

    def test_invalid_transition_raises(self):
        from core.v2.models import Task
        t = Task(goal="test")
        t.transition(TaskStatus.PLANNING)  # 合法
        with pytest.raises(TransitionError):
            t.transition(TaskStatus.ACCEPTED)  # 跳跃，非法

    def test_submit_flow(self):
        assert can_transition_task(TaskStatus.DRAFT, TaskStatus.PLANNING)
        assert can_transition_task(TaskStatus.DRAFT, TaskStatus.CANCELLED)

    def test_reject_from_review(self):
        assert can_transition_task(TaskStatus.READY_FOR_REVIEW, TaskStatus.REVISION_REQUESTED)
        assert can_transition_task(TaskStatus.READY_FOR_REVIEW, TaskStatus.ACCEPTED)

    def test_fail_from_running(self):
        assert can_transition_task(TaskStatus.RUNNING, TaskStatus.FAILED)
        assert can_transition_task(TaskStatus.VERIFYING, TaskStatus.FAILED)


# ═══════════════════════════════════════════════════
# Step 状态机
# ═══════════════════════════════════════════════════

class TestStepStatusTransitions:
    def test_full_lifecycle(self):
        s = StepStatus.QUEUED
        for next_s in [StepStatus.LEASED, StepStatus.STARTING, StepStatus.RUNNING,
                       StepStatus.VERIFYING, StepStatus.SUCCEEDED]:
            assert can_transition_step(s, next_s), f"{s} → {next_s}"
            s = next_s
        assert is_terminal(s)

    def test_pause_resume(self):
        s = StepStatus.RUNNING
        assert can_transition_step(s, StepStatus.PAUSED)
        s = StepStatus.PAUSED
        assert can_transition_step(s, StepStatus.RUNNING)

    def test_retry_flow(self):
        s = StepStatus.RUNNING
        assert can_transition_step(s, StepStatus.RETRYING)
        s = StepStatus.RETRYING
        assert can_transition_step(s, StepStatus.QUEUED)

    def test_escalate_flow(self):
        s = StepStatus.RUNNING
        assert can_transition_step(s, StepStatus.ESCALATING)
        s = StepStatus.ESCALATING
        assert can_transition_step(s, StepStatus.QUEUED)

    def test_approval_flow(self):
        s = StepStatus.RUNNING
        assert can_transition_step(s, StepStatus.AWAITING_APPROVAL)
        s = StepStatus.AWAITING_APPROVAL
        assert can_transition_step(s, StepStatus.RUNNING)

    def test_lease_expiry(self):
        assert can_transition_step(StepStatus.LEASED, StepStatus.QUEUED)
        assert can_transition_step(StepStatus.LEASED, StepStatus.STARTING)

    def test_cannot_skip_steps(self):
        assert not can_transition_step(StepStatus.QUEUED, StepStatus.RUNNING)
        assert not can_transition_step(StepStatus.STARTING, StepStatus.SUCCEEDED)

    def test_fail_from_running_or_verifying(self):
        assert can_transition_step(StepStatus.RUNNING, StepStatus.FAILED)
        assert can_transition_step(StepStatus.STARTING, StepStatus.FAILED)
        assert can_transition_step(StepStatus.VERIFYING, StepStatus.FAILED)


# ═══════════════════════════════════════════════════
# Attempt 状态机
# ═══════════════════════════════════════════════════

class TestAttemptStatusTransitions:
    def test_full_lifecycle(self):
        s = AttemptStatus.PENDING
        for next_s in [AttemptStatus.LEASED, AttemptStatus.STARTING,
                       AttemptStatus.RUNNING, AttemptStatus.SUCCEEDED]:
            assert can_transition_attempt(s, next_s), f"{s} → {next_s}"
            s = next_s
        assert is_terminal(s)

    def test_pause_resume(self):
        s = AttemptStatus.RUNNING
        assert can_transition_attempt(s, AttemptStatus.PAUSED)
        s = AttemptStatus.PAUSED
        assert can_transition_attempt(s, AttemptStatus.RUNNING)

    def test_fail(self):
        assert can_transition_attempt(AttemptStatus.RUNNING, AttemptStatus.FAILED)
        assert can_transition_attempt(AttemptStatus.STARTING, AttemptStatus.FAILED)

    def test_cancel(self):
        for s in [AttemptStatus.PENDING, AttemptStatus.LEASED, AttemptStatus.STARTING,
                  AttemptStatus.RUNNING, AttemptStatus.PAUSED]:
            assert can_transition_attempt(s, AttemptStatus.CANCELLED), f"不能从 {s} 取消"


# ═══════════════════════════════════════════════════
# 工具函数
# ═══════════════════════════════════════════════════

class TestHelpers:
    def test_is_terminal_task(self):
        assert is_terminal(TaskStatus.ACCEPTED)
        assert is_terminal(TaskStatus.FAILED)
        assert is_terminal(TaskStatus.CANCELLED)
        assert not is_terminal(TaskStatus.RUNNING)

    def test_is_terminal_step(self):
        assert is_terminal(StepStatus.SUCCEEDED)
        assert is_terminal(StepStatus.FAILED)
        assert not is_terminal(StepStatus.RUNNING)

    def test_is_terminal_attempt(self):
        assert is_terminal(AttemptStatus.SUCCEEDED)
        assert not is_terminal(AttemptStatus.RUNNING)

    def test_summarize_transitions(self):
        summary = summarize_transitions()
        assert "task" in summary
        assert "step" in summary
        assert "attempt" in summary
        assert len(summary["task"]) == len(TaskStatus)
        assert len(summary["step"]) == len(StepStatus)
        assert len(summary["attempt"]) == len(AttemptStatus)


# ═══════════════════════════════════════════════════
# 验证所有合法转换都在表中
# ═══════════════════════════════════════════════════

class TestCoverage:
    def test_all_task_statuses_have_rules(self):
        """每个状态都有转换规则"""
        for status in TaskStatus:
            # 至少能转换到某个状态，或者是终态
            can_go = any(can_transition_task(status, t) for t in TaskStatus if t != status)
            if not can_go:
                assert is_terminal(status), f"{status} 既不是终态也没有任何转换"

    def test_all_step_statuses_have_rules(self):
        for status in StepStatus:
            can_go = any(can_transition_step(status, t) for t in StepStatus if t != status)
            if not can_go:
                assert is_terminal(status), f"{status} 既不是终态也没有任何转换"

    def test_all_attempt_statuses_have_rules(self):
        for status in AttemptStatus:
            can_go = any(can_transition_attempt(status, t) for t in AttemptStatus if t != status)
            if not can_go:
                assert is_terminal(status), f"{status} 既不是终态也没有任何转换"


# ═══════════════════════════════════════════════════
# 特定场景的非法转换
# ═══════════════════════════════════════════════════

class TestIllegalTransitions:
    def test_task_cannot_skip_planning(self):
        assert not can_transition_task(TaskStatus.DRAFT, TaskStatus.READY)

    def test_task_cannot_go_back_from_accepted(self):
        assert not can_transition_task(TaskStatus.ACCEPTED, TaskStatus.READY_FOR_REVIEW)
        assert not can_transition_task(TaskStatus.ACCEPTED, TaskStatus.RUNNING)
        assert not can_transition_task(TaskStatus.ACCEPTED, TaskStatus.FAILED)

    def test_step_cannot_skip_leased(self):
        assert not can_transition_step(StepStatus.QUEUED, StepStatus.STARTING)

    def test_step_cannot_go_directly_to_succeeded(self):
        assert not can_transition_step(StepStatus.RUNNING, StepStatus.SUCCEEDED)
        assert not can_transition_step(StepStatus.LEASED, StepStatus.SUCCEEDED)

    def test_attempt_cannot_skip_leased(self):
        assert not can_transition_attempt(AttemptStatus.PENDING, AttemptStatus.RUNNING)
        assert not can_transition_attempt(AttemptStatus.PENDING, AttemptStatus.SUCCEEDED)