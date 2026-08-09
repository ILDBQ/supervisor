"""v2 Runtime — v2 执行路径的编排入口

职责：创建 Task → 生成 Plan → 调度 Step → 执行 Attempt → 收集事件
约束：与旧核心完全隔离，不引用 core/supervisor.py
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from core.v2.models import (
    Task, Plan, Step, Attempt, Event, check_invariants,
)
from core.v2.state_machine import (
    TaskStatus, StepStatus, AttemptStatus, is_terminal,
)
from core.v2.planner import Planner
from core.v2.policy import PolicyEngine, RiskLevel
from core.v2.verifier import Verifier
from core.v2.agent_router import AgentRouter, AgentResult, ExecutionTier
from core.v2.approval import ApprovalManager, ApprovalRequest, ApprovalDecision, ApprovalStatus
from worker.process_wrapper import ProcessWrapper, ProcessResult


@dataclass
class V2Result:
    """v2 执行结果"""
    task_id: str
    plan_id: str
    status: str
    steps: list[dict]
    events: list[dict]
    duration: float
    stdout: str = ""
    stderr: str = ""


class V2Runtime:
    """v2 执行路径

    生命周期：
        1. runtime.run("写代码")  → 创建 Task → Plan → Steps
        2. 依次执行 Step（并行处理无依赖步骤）
        3. 每个 Step 通过 ProcessWrapper 执行 Attempt
        4. 收集事件，更新状态
        5. 返回 V2Result
    """

    def __init__(self, v2_dir: str | None = None, router: AgentRouter | None = None):
        self._v2_dir = Path(v2_dir or os.path.expanduser("~/.supervisor/v2"))
        self._workspace_dir = self._v2_dir / "workspace"
        self._logs_dir = self._v2_dir / "logs"
        self._data_dir = self._v2_dir / "data"
        self._tasks: dict[str, Task] = {}
        self._planner = Planner()
        self._policy = PolicyEngine()
        self._verifier = Verifier()
        self._router = router or AgentRouter()
        self._approvals = ApprovalManager()
        self._approval_handler: callable | None = None
        self._running: dict[str, asyncio.Task] = {}  # task_id → 后台任务

        # 确保目录存在
        for d in [self._workspace_dir, self._logs_dir, self._data_dir]:
            d.mkdir(parents=True, exist_ok=True)

    # ── 运行入口 ──────────────────────────────────

    async def run(
        self,
        goal: str,
        task_id: str | None = None,
        timeout: int = 300,
        tier: ExecutionTier = ExecutionTier.STANDARD,
    ) -> V2Result:
        """执行一个目标"""
        start_time = time.time()

        # 1. 创建 Task
        task = Task(goal=goal, title=goal[:60])
        if task_id:
            task.id = task_id
        task.transition(TaskStatus.PLANNING)

        # 2. 生成 Plan
        plan = self._create_plan(task)
        task.plan_id = plan.id
        task.transition(TaskStatus.READY)
        task.transition(TaskStatus.RUNNING)
        # 立即落库：执行中/等待审批时持久化状态可见（而非 DRAFT）
        self.save_state(task)

        # 3. 执行 Step
        step_results = await self._execute_steps(plan, task, timeout, tier)

        # 4. 完成
        all_succeeded = all(s["status"] == "succeeded" for s in step_results)
        if all_succeeded:
            task.transition(TaskStatus.VERIFYING)
            task.transition(TaskStatus.READY_FOR_REVIEW)
        else:
            task.transition(TaskStatus.FAILED)

        # 保存状态
        self.save_state(task)

        duration = time.time() - start_time

        # 收集所有事件
        all_events = []
        for sr in step_results:
            all_events.extend(sr.get("events", []))

        return V2Result(
            task_id=task.id,
            plan_id=plan.id,
            status=task.status.value,
            steps=step_results,
            events=all_events,
            duration=duration,
        )

    # ── 批量执行 ──────────────────────────────────

    async def run_batch(
        self,
        goals: list[str],
        max_concurrent: int = 3,
        timeout: int = 300,
        tier: ExecutionTier = ExecutionTier.STANDARD,
    ) -> list[V2Result]:
        """并行执行多个目标（带并发控制）

        Args:
            goals: 目标列表
            max_concurrent: 最大并行数
            timeout: 单任务超时
            tier: 执行档位

        Returns:
            完成后的结果列表（与 goals 顺序一致）
        """
        if max_concurrent <= 0:
            raise ValueError("max_concurrent 必须大于 0")

        semaphore = asyncio.Semaphore(max_concurrent)

        async def _run_one(goal: str) -> V2Result:
            async with semaphore:
                try:
                    return await self.run(goal, timeout=timeout, tier=tier)
                except Exception as e:
                    # 异常也返回 failed 结果，保证与 goals 1:1 对应
                    self._log("batch.task_failed", {"goal": goal[:80], "error": str(e)})
                    return V2Result(
                        task_id="",
                        plan_id="",
                        status="failed",
                        steps=[],
                        events=[],
                        duration=0.0,
                    )

        results = await asyncio.gather(*[_run_one(g) for g in goals])

        # 与 goals 顺序严格一致（失败任务返回 status=failed）
        return list(results)

    # ── 后台任务 / 取消 / 重试 ────────────────────

    def submit(self, goal: str, timeout: int = 300) -> str:
        """提交任务到后台执行，立即返回 task_id

        适用于需要后台运行 + 随时取消的场景。
        """
        task = Task(goal=goal, title=goal[:60])
        self._tasks[task.id] = task
        self.save_state(task)

        async def _run_and_store():
            try:
                await self.run(goal, task_id=task.id, timeout=timeout)
            finally:
                self._running.pop(task.id, None)

        self._running[task.id] = asyncio.create_task(_run_and_store())
        return task.id

    async def cancel_task(self, task_id: str) -> bool:
        """取消运行中的任务

        顺序：先杀 Agent 子进程 → 再取消后台 asyncio 任务 → 更新状态。
        确保跨进程 cancel 真实终止进程，而非只改状态。
        """
        # 1. 先终止 Agent 子进程（防止 asyncio 取消后子进程变孤儿）
        if hasattr(self._router, "cancel_current"):
            try:
                await self._router.cancel_current()
            except Exception:
                pass

        # 2. 取消后台 asyncio 任务
        running = self._running.get(task_id)
        if running:
            running.cancel()
            try:
                await running
            except (asyncio.CancelledError, Exception):
                pass
            self._running.pop(task_id, None)

        # 3. 更新状态
        task = self._tasks.get(task_id) or self.load_task(task_id)
        if task:
            if task.status not in (TaskStatus.ACCEPTED, TaskStatus.FAILED, TaskStatus.CANCELLED):
                try:
                    task.transition(TaskStatus.CANCELLED)
                except Exception:
                    task.status = TaskStatus.CANCELLED
            self.save_state(task)
            return True
        return bool(running)

    async def shutdown(self) -> int:
        """优雅关闭：取消所有运行中的后台任务，返回取消数"""
        cancelled = 0
        for task_id in list(self._running.keys()):
            try:
                await self.cancel_task(task_id)
                cancelled += 1
            except Exception:
                pass
        return cancelled

    async def retry_task(self, task_id: str, timeout: int = 300) -> str | None:
        """重试任务（复用 task_id，重新规划执行）

        Returns:
            新 task_id（成功）或 None（任务不存在/仍在运行）
        """
        task = self._tasks.get(task_id) or self.load_task(task_id)
        if not task:
            return None
        if task_id in self._running:
            return None  # 已在运行

        # 从当前状态恢复执行
        await self.run(task.goal, task_id=task.id, timeout=timeout)
        return task.id

    def running_task_ids(self) -> list[str]:
        """返回当前运行中的任务 ID"""
        return list(self._running.keys())

    # ── Plan 生成 ─────────────────────────────────

    def _create_plan(self, task: Task) -> Plan:
        """根据目标生成 Plan（使用 Planner）"""
        result = self._planner.create_plan(task)
        plan = result.plan
        # 保存规划日志
        self._log("plan.created", {
            "task_id": task.id,
            "steps": len(plan.steps),
            "rationale": result.rationale,
        })
        return plan

    # ── Step 执行 ─────────────────────────────────

    async def _execute_steps(
        self,
        plan: Plan,
        task: Task,
        default_timeout: int,
        tier: ExecutionTier,
    ) -> list[dict]:
        """执行 Plan 中的所有 Step"""
        results = []

        for step in plan.steps:
            step_result = await self._execute_step(step, task, default_timeout, tier)
            results.append(step_result)

        return results

    async def _execute_step(
        self,
        step: Step,
        task: Task,
        default_timeout: int,
        tier: ExecutionTier,
    ) -> dict:
        """执行单个 Step — 通过 Agent Router 调用真实 Agent"""
        step.transition(StepStatus.LEASED)
        step.transition(StepStatus.STARTING)
        step.transition(StepStatus.RUNNING)

        # 创建 Attempt
        seq = step.next_attempt_sequence()
        best_agent = self._router.select_best(
            self._router.detect_capabilities(step.goal), tier
        )
        attempt = Attempt(
            step_id=step.id,
            sequence=seq,
            worker_id="local",
            agent_profile=best_agent.agent_name if best_agent else "unknown",
            fencing_token=1,
        )
        attempt.transition(AttemptStatus.LEASED)

        # 创建工作区
        workspace = self._workspace_dir / attempt.id
        workspace.mkdir(exist_ok=True)

        # ── 执行前策略检查 ──
        # 对目标文本做风险检测，R3/R4 危险操作在执行前必须审批
        pre_allowed, pre_reason = await self._enforce_policy(step, attempt, step.goal)
        if not pre_allowed:
            self._log("step.blocked_by_policy", {
                "step_id": step.id,
                "reason": pre_reason,
            })
            # attempt 尚未运行，转 CANCELLED（LEASED → CANCELLED 合法）
            attempt.transition(AttemptStatus.CANCELLED)
            step.transition(StepStatus.FAILED)
            self._cleanup_workspace(attempt.id)
            return {
                "step_id": step.id,
                "label": step.label,
                "status": "failed",
                "agent": "blocked",
                "attempts": [{
                    "id": attempt.id,
                    "sequence": attempt.sequence,
                    "status": "failed",
                    "duration": 0,
                    "events": [],
                }],
                "events": [],
                "stdout": "",
                "stderr": pre_reason,
            }

        # 通过 Agent Router 执行（带 Agent 失败升级）
        attempt.transition(AttemptStatus.STARTING)
        attempt.transition(AttemptStatus.RUNNING)

        agent_result = await self._router.execute(
            step.goal,
            tier=tier,
            timeout=default_timeout,
        )

        # 记录事件
        events = self._agent_result_to_events(attempt.id, agent_result)
        for ev in events:
            attempt.events.append(ev)

        # ── 执行后输出扫描（兜底） ──
        # CLI Agent 执行过程不透明，只能扫描产出。
        # 若输出含 R3/R4 危险内容，不得标记 SUCCEEDED，需人工复核。
        if agent_result.success and agent_result.output:
            post_allowed, post_reason = await self._enforce_policy(
                step, attempt, agent_result.output
            )
            if not post_allowed:
                self._log("step.output_blocked", {
                    "step_id": step.id,
                    "reason": post_reason,
                    "output_preview": agent_result.output[:100],
                })
                attempt.transition(AttemptStatus.FAILED)
                step.transition(StepStatus.FAILED)
                self._cleanup_workspace(attempt.id)
                return {
                    "step_id": step.id,
                    "label": step.label,
                    "status": "failed",
                    "agent": agent_result.agent_name,
                    "attempts": [{
                        "id": attempt.id,
                        "sequence": attempt.sequence,
                        "status": "failed",
                        "duration": attempt.duration,
                        "events": [e.to_dict() for e in attempt.events],
                    }],
                    "events": [e.to_dict() for e in attempt.events],
                    "stdout": agent_result.output,
                    "stderr": f"[安全拦截] {post_reason}",
                }

        # 更新状态
        attempt.duration = agent_result.duration
        if agent_result.success:
            attempt.transition(AttemptStatus.SUCCEEDED)
            # 自动验证验收标准
            step.transition(StepStatus.VERIFYING)
            verify_report = self._verifier.verify(
                criteria=step.acceptance,
                stdout=agent_result.output,
                stderr=agent_result.error,
                files_modified=[],  # Agent 执行产物在工作区内
                workspace_dir=str(workspace),
            )
            self._log("step.verified", {
                "step_id": step.id,
                "report": verify_report.to_dict(),
            })
            if verify_report.overall == "PASSED":
                step.transition(StepStatus.SUCCEEDED)
            else:
                self._log("step.verification_failed", {
                    "step_id": step.id,
                    "failures": verify_report.failed,
                })
                step.transition(StepStatus.FAILED)
        else:
            attempt.transition(AttemptStatus.FAILED)
            step.transition(StepStatus.FAILED)

        # 清理工作区
        self._cleanup_workspace(attempt.id)

        return {
            "step_id": step.id,
            "label": step.label,
            "status": step.status.value,
            "agent": agent_result.agent_name,
            "attempts": [{
                "id": attempt.id,
                "sequence": attempt.sequence,
                "status": attempt.status.value,
                "duration": attempt.duration,
                "events": [e.to_dict() for e in attempt.events],
            }],
            "events": [e.to_dict() for e in attempt.events],
            "stdout": agent_result.output,
            "stderr": agent_result.error,
        }

    @staticmethod
    def _agent_result_to_events(attempt_id: str, result: AgentResult) -> list[Event]:
        """将 AgentResult 转换为事件列表"""
        seq = [0]
        events = []

        def _mk(etype: str, data: dict) -> Event:
            seq[0] += 1
            return Event(
                attempt_id=attempt_id,
                sequence=seq[0],
                event_type=etype,
                data=data,
                source="CONTROL_PLANE",
            )

        events.append(_mk("attempt.started", {
            "agent": result.agent_name,
            "tier": result.tier,
        }))
        if result.success:
            events.append(_mk("agent.completed", {
                "agent": result.agent_name,
                "duration": round(result.duration, 2),
                "output_preview": result.output[:200],
            }))
        else:
            events.append(_mk("agent.failed", {
                "agent": result.agent_name,
                "error": result.error[:200],
                "duration": round(result.duration, 2),
            }))
        events.append(_mk("attempt.completed", {
            "success": result.success,
            "duration": round(result.duration, 2),
        }))
        return events

    # ── 命令构建 ─────────────────────────────────

    # ── 策略检查 ──────────────────────────────────

    def set_approval_handler(self, handler: callable) -> None:
        """设置审批处理器。

        handler(attempt, check_result) -> bool
          返回 True = 批准，False = 拒绝
        """
        self._approval_handler = handler

    async def _enforce_policy(self, step: Step, attempt: Attempt, text: str) -> tuple[bool, str]:
        """执行前策略检查 — 危险操作必须审批，否则阻断。

        Returns:
            (allowed, reason) — allowed=False 时 reason 说明原因
        """
        result = self._policy.check_command(text)

        if not result.requires_approval:
            # R0-R2: 放行（R1/R2 记录审计）
            if result.risk_level.value in ("R1", "R2"):
                self._log("policy.audited", {
                    "step_id": step.id,
                    "risk": result.risk_level.value,
                    "text": text[:100],
                })
            return True, ""

        # R3/R4: 需要审批
        self._log("policy.approval_requested", {
            "step_id": step.id,
            "attempt_id": attempt.id,
            "risk": result.risk_level.value,
            "violations": result.violations,
            "text": text[:150],
        })

        # 创建审批请求
        req = self._approvals.create_request(
            attempt_id=attempt.id,
            action="COMMAND_EXEC",
            target=text[:150],
            risk_level=result.risk_level.value,
            context="; ".join(v["description"] for v in result.violations),
        )

        if self._approval_handler:
            approved = await self._approval_handler(attempt, req, result)
            if approved:
                # 批准 — 签发限定范围授权
                grant = self._policy.create_grant(
                    task_id=step.plan_id,
                    step_id=step.id,
                    attempt_id=attempt.id,
                    action="COMMAND_EXEC",
                    scope=text[:200],
                    max_uses=result.requires_second_approval and 1 or 3,
                )
                self._log("policy.approved", {
                    "step_id": step.id,
                    "grant_id": grant.id,
                    "risk": result.risk_level.value,
                })
                self._approvals.resolve(req.id, ApprovalDecision.APPROVED)
                return True, ""

        # 拒绝或无审批渠道 — 阻断（安全默认）
        self._log("policy.blocked", {
            "step_id": step.id,
            "risk": result.risk_level.value,
            "reason": "无审批渠道或用户拒绝",
        })
        if self._approval_handler:
            self._approvals.resolve(req.id, ApprovalDecision.REJECTED)
        return False, f"危险操作被阻断 (R{result.risk_level.value}): {text[:80]}"

    # ── 日志 ──────────────────────────────────────

    def _log(self, event_type: str, data: dict) -> None:
        """记录日志"""
        import json
        log_file = self._logs_dir / f"runtime.log"
        with open(log_file, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "event": event_type,
                "data": data,
                "timestamp": time.time(),
            }, ensure_ascii=False) + "\n")

    # ── 工作区管理 ────────────────────────────────

    def _cleanup_workspace(self, attempt_id: str) -> None:
        """清理工作区"""
        ws = self._workspace_dir / attempt_id
        if ws.exists():
            import shutil
            try:
                shutil.rmtree(ws)
            except Exception:
                pass

    # ── 持久化 ────────────────────────────────────

    def save_state(self, task: Task) -> None:
        """保存 Task 状态到磁盘"""
        task_file = self._data_dir / f"{task.id}.json"
        task_file.write_text(
            json.dumps(task.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def load_task(self, task_id: str) -> Task | None:
        """从磁盘加载 Task"""
        task_file = self._data_dir / f"{task_id}.json"
        if not task_file.exists():
            return None
        data = json.loads(task_file.read_text("utf-8"))
        task = Task(
            id=data["id"],
            title=data.get("title", ""),
            goal=data.get("goal", ""),
            status=TaskStatus(data["status"]),
        )
        return task

    def list_tasks(self) -> list[Task]:
        """列出所有已保存的 Task"""
        tasks = []
        for f in sorted(self._data_dir.glob("*.json")):
            try:
                data = json.loads(f.read_text("utf-8"))
                task = Task(
                    id=data["id"],
                    title=data.get("title", ""),
                    goal=data.get("goal", ""),
                    status=TaskStatus(data["status"]),
                    created_at=datetime.fromisoformat(data["created_at"]),
                    updated_at=datetime.fromisoformat(data["updated_at"]),
                )
                tasks.append(task)
            except Exception:
                pass
        return tasks

    def search_tasks(
        self,
        query: str = "",
        status: str | None = None,
        limit: int = 50,
    ) -> list[Task]:
        """历史查询：按关键词、状态筛选，按更新时间倒序

        Args:
            query: 在 goal/title 中模糊匹配
            status: 状态筛选（TaskStatus 值，如 "failed"）
            limit: 返回数量上限

        Returns:
            符合条件的 Task 列表（按 updated_at 倒序）
        """
        tasks = self.list_tasks()

        # 状态筛选
        if status:
            tasks = [t for t in tasks if t.status.value == status]

        # 关键词筛选
        if query:
            q = query.lower()
            tasks = [
                t for t in tasks
                if q in (t.goal or "").lower() or q in (t.title or "").lower()
            ]

        # 按更新时间倒序
        tasks.sort(key=lambda t: t.updated_at, reverse=True)
        return tasks[:limit]