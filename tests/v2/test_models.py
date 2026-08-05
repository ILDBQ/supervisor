"""测试 v2 领域模型"""

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest
from core.v2.models import (
    Task, Plan, Step, Attempt, Event, check_invariants,
)
from core.v2.state_machine import (
    TaskStatus, StepStatus, AttemptStatus, is_terminal,
)


class TestTaskModel:
    def test_create_task(self):
        t = Task(goal="写一个 Python 脚本")
        assert t.id is not None
        assert t.status == TaskStatus.DRAFT
        assert t.goal == "写一个 Python 脚本"

    def test_task_transition(self):
        t = Task(goal="test")
        t.transition(TaskStatus.PLANNING)
        assert t.status == TaskStatus.PLANNING

    def test_task_to_dict(self):
        t = Task(goal="test", title="测试")
        d = t.to_dict()
        assert d["goal"] == "test"
        assert d["title"] == "测试"
        assert d["status"] == "draft"

    def test_repr(self):
        t = Task(goal="test")
        r = repr(t)
        assert "Task" in r
        assert t.id[:8] in r


class TestPlanModel:
    def test_create_plan(self):
        p = Plan(task_id="task1", version=1, rationale="简单任务")
        assert p.id is not None
        assert p.status == "draft"

    def test_plan_with_steps(self):
        steps = [
            Step(label="scan", goal="扫描"),
            Step(label="code", goal="编码", depends_on=["scan"]),
        ]
        p = Plan(task_id="t1", steps=steps)
        assert len(p.steps) == 2

    def test_plan_to_dict(self):
        p = Plan(task_id="t1")
        d = p.to_dict()
        assert d["task_id"] == "t1"
        assert d["version"] == 1


class TestStepModel:
    def test_create_step(self):
        s = Step(label="lint", goal="代码风格检查")
        assert s.status == StepStatus.QUEUED
        assert s.max_attempts == 3

    def test_step_transition(self):
        s = Step(label="test")
        s.transition(StepStatus.LEASED)
        assert s.status == StepStatus.LEASED

    def test_next_attempt_sequence(self):
        s = Step(label="test")
        assert s.next_attempt_sequence() == 1
        assert s.next_attempt_sequence() == 2
        assert s.attempt_sequence == 2

    def test_depends_on(self):
        s = Step(label="report", depends_on=["lint", "security"])
        assert len(s.depends_on) == 2

    def test_to_dict(self):
        s = Step(label="test", goal="测试")
        d = s.to_dict()
        assert d["label"] == "test"
        assert d["status"] == "queued"


class TestAttemptModel:
    def test_create_attempt(self):
        a = Attempt(step_id="step1", worker_id="local", agent_profile="claude_code")
        assert a.status == AttemptStatus.PENDING
        assert a.sequence == 1

    def test_attempt_transition(self):
        a = Attempt(step_id="s1")
        a.transition(AttemptStatus.LEASED)
        assert a.status == AttemptStatus.LEASED

    def test_next_event_sequence(self):
        a = Attempt(step_id="s1")
        assert a.next_event_sequence() == 1
        assert a.next_event_sequence() == 2

    def test_fencing_token(self):
        a1 = Attempt(step_id="s1", fencing_token=1)
        a2 = Attempt(step_id="s1", fencing_token=2)
        assert a2.fencing_token > a1.fencing_token

    def test_to_dict(self):
        a = Attempt(step_id="s1")
        d = a.to_dict()
        assert d["step_id"] == "s1"
        assert d["sequence"] == 1


class TestEventModel:
    def test_create_event(self):
        e = Event(attempt_id="a1", event_type="command.executed",
                  data={"command": "echo hello"}, source="WORKER")
        assert e.sequence == 1
        assert e.event_type == "command.executed"

    def test_auto_sequence(self):
        e1 = Event(attempt_id="a1", sequence=1, event_type="attempt.started")
        e2 = Event(attempt_id="a1", sequence=2, event_type="command.executed")
        assert e2.sequence > e1.sequence

    def test_to_dict(self):
        e = Event(attempt_id="a1", event_type="test", data={"key": "val"})
        d = e.to_dict()
        assert d["event_type"] == "test"
        assert d["data"]["key"] == "val"


class TestInvariants:
    def test_no_violations_empty(self):
        violations = check_invariants()
        assert len(violations) == 0

    def test_dependency_not_met(self):
        s1 = Step(id="a", label="前置", status=StepStatus.QUEUED)
        s2 = Step(id="b", label="后置", depends_on=["a"], status=StepStatus.LEASED)
        violations = check_invariants(steps=[s1, s2])
        assert len(violations) > 0
        assert "a" in violations[0] or "b" in violations[0]

    def test_dependency_met(self):
        s1 = Step(id="a", label="前置", status=StepStatus.SUCCEEDED)
        s2 = Step(id="b", label="后置", depends_on=["a"], status=StepStatus.LEASED)
        violations = check_invariants(steps=[s1, s2])
        # 依赖已满足，不应有违反
        dep_violations = [v for v in violations if "依赖" in v]
        assert len(dep_violations) == 0

    def test_terminal_task_violation(self):
        t = Task(goal="test")
        t.transition(TaskStatus.CANCELLED)
        violations = check_invariants(task=t)
        # 终态本身不违法，但不可再转换
        assert is_terminal(t.status)