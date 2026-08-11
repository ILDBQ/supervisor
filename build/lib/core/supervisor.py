"""Supervisor Core — 主循环：任务生命周期管理"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path

from core.task import Task, TaskStatus
from core.security import SecurityGate, SecurityAction, ApprovalResult, SecurityCheckResult
from core.diagnosis import DiagnosisEngine, RemedyLevel, ErrorCategory
from adapters.base import BaseAdapter, TaskResult
from adapters.registry import AdapterRegistry
from scheduler.dispatcher import Dispatcher
from scheduler.monitor import TaskMonitor
from scheduler.parallel import ParallelScheduler, BatchProgress
from config.settings import Settings
from utils.logging import AuditLogger
from utils.notifications import (
    Notification, NotificationEvent,
    BaseNotifier, CompositeNotifier, create_default_notifier,
)
from core.repository import TaskRepository


class Supervisor:
    """监督引擎主循环"""

    def __init__(
        self,
        registry: AdapterRegistry | None = None,
        settings: Settings | None = None,
        security_gate: SecurityGate | None = None,
        logger: AuditLogger | None = None,
        repository: TaskRepository | None = None,
        notifier: BaseNotifier | None = None,
    ):
        self.settings = settings or Settings.get_instance()
        self.registry = registry or AdapterRegistry()
        self.dispatcher = Dispatcher(self.registry, self.settings)
        self.security_gate = security_gate or SecurityGate()
        self.logger = logger or AuditLogger(self.settings.log_dir)
        self.monitor = TaskMonitor()
        self.parallel = ParallelScheduler(max_concurrent=3)
        self.diagnosis = DiagnosisEngine()
        self.repository = repository or TaskRepository()
        self.notifier = notifier or create_default_notifier()
        self._tasks: dict[str, Task] = {}

        # 启动时从持久化存储加载历史任务
        self._load_history()
        self._user_approval_callback: callable | None = None

    def _load_history(self) -> None:
        """从持久化存储加载历史任务"""
        try:
            tasks = self.repository.load_recent(200)
            for t in tasks:
                self._tasks[t.id] = t
        except Exception as e:
            self.logger.log("system.warning", {
                "message": f"加载历史任务失败: {e}",
            })

    def _save_task(self, task: Task) -> None:
        """保存任务到持久化存储"""
        try:
            self.repository.save_task(task)
        except Exception as e:
            self.logger.log("system.warning", {
                "message": f"保存任务失败: {e}",
            })

    def set_user_approval_callback(self, callback: callable) -> None:
        """设置用户审批回调函数"""
        self._user_approval_callback = callback

    # ── 任务生命周期 ──────────────────────────────────

    def create_task(self, prompt: str, description: str = "") -> Task:
        """创建新任务"""
        task = Task(prompt=prompt, description=description)
        self._tasks[task.id] = task
        self._save_task(task)
        self.logger.log_task_created(task.id, prompt)
        return task

    async def run_task(self, task: Task) -> Task:
        """执行单个任务的完整生命周期"""
        # 1. 分配适配器
        task.transition(TaskStatus.ASSIGNED)

        # 支持强制指定适配器
        force_agent = task.metadata.get("force_agent")
        if force_agent:
            adapter = self.registry.get(force_agent)
            if not adapter:
                task.transition(TaskStatus.FAILED)
                task.error = f"指定的适配器 '{force_agent}' 不存在"
                self.logger.log_error(task.id, task.error)
                return task
        else:
            adapter = self.dispatcher.select_adapter(task.prompt)

        if not adapter:
            task.transition(TaskStatus.FAILED)
            task.error = "没有可用的适配器"
            self.logger.log_error(task.id, task.error)
            return task

        task.agent = adapter.name
        self.dispatcher.record_assignment(adapter.name)
        self.logger.log_task_assigned(task.id, adapter.name)

        # 2. 执行任务
        task.transition(TaskStatus.RUNNING)
        await self.notifier.send(Notification.from_task(NotificationEvent.TASK_STARTED, task))
        self.monitor.start_monitoring(task.id)
        result = await adapter.run(task)
        task.result = result.output
        monitor_stats = self.monitor.stop_monitoring(task.id)

        if not result.success:
            return await self._handle_failure(task, result, adapter)

        # 3. 安全审查
        task.transition(TaskStatus.REVIEWING)
        security_findings = self.security_gate.check(result)
        text_findings = self.security_gate.check_text(result.output)
        all_findings = security_findings + text_findings

        self.logger.log_security_check(
            task.id, "review", [f.to_dict() if hasattr(f, 'to_dict') else str(f) for f in all_findings]
        )

        if self.security_gate.has_blockers(all_findings):
            # 有阻断项 → 需要用户审批
            approved = await self._request_user_approval(task, all_findings, result)
            if not approved:
                task.error = "用户拒绝了安全审查"
                return task
            # 回调已处理状态转换到 APPROVED
        else:
            task.transition(TaskStatus.APPROVED)

        # 4. 落地结果
        await self._write_result(task, result)
        task.transition(TaskStatus.COMPLETED)
        self.dispatcher.record_completion(adapter.name)
        self.logger.log_task_completed(task.id, True)
        self._save_task(task)
        await self.notifier.send(Notification.from_task(NotificationEvent.TASK_COMPLETED, task))

        return task

    async def cancel_task(self, task_id: str) -> bool:
        """取消正在运行的任务"""
        task = self._tasks.get(task_id)
        if not task:
            return False

        if task.status not in (TaskStatus.RUNNING, TaskStatus.REVIEWING, TaskStatus.AWAITING_USER):
            return False

        # 通过适配器取消子进程
        adapter = self.registry.get(task.agent) if task.agent else None
        if adapter:
            await adapter.cancel(task_id)

        task.transition(TaskStatus.CANCELLED)
        self.dispatcher.record_completion(task.agent or "")
        self._save_task(task)
        self.logger.log("task.cancelled", {"task_id": task_id})
        await self.notifier.send(Notification.from_task(NotificationEvent.TASK_CANCELLED, task))
        return True

    async def _handle_failure(
        self, task: Task, result: TaskResult, adapter: BaseAdapter
    ) -> Task:
        """处理任务失败 — 诊断 + 自愈 + 升级"""
        if task.status != TaskStatus.FAILED:
            task.transition(TaskStatus.FAILED)
        task.error = result.error
        self._save_task(task)
        self.logger.log_error(task.id, result.error)
        await self.notifier.send(Notification.from_task(NotificationEvent.TASK_FAILED, task))

        # 1. 诊断错误
        task.transition(TaskStatus.DIAGNOSING)
        diagnosis = self.diagnosis.diagnose(task.id, result.error or "")
        history = self.diagnosis.get_history(task.id)

        self.logger.log("task.diagnosis", {
            "task_id": task.id,
            "category": str(diagnosis.category),
            "confidence": diagnosis.confidence,
        })

        # 2. 提出修复方案
        remedy = self.diagnosis.propose_remedy(diagnosis, history)

        self.logger.log("task.remedy", {
            "task_id": task.id,
            "level": str(remedy.level),
            "description": remedy.description,
        })

        # 3. 执行修复
        if remedy.level in (RemedyLevel.L5_USER,):
            # L5: 求助用户
            task.transition(TaskStatus.AWAITING_USER)
            task.error = f"自愈失败: {remedy.description}"
            self.diagnosis.record_result(task.id, remedy.level, False, "用户介入")
            return task

        elif remedy.level == RemedyLevel.L4_ESCALATE:
            # L4: 升级到另一个工具
            task.transition(TaskStatus.RETRYING)
            task.retry_count += 1
            # 找另一个适配器重试
            other = self._find_alternative_adapter(adapter.name, task.prompt)
            if other:
                self.logger.log("task.escalate", {
                    "task_id": task.id,
                    "from": adapter.name,
                    "to": other.name,
                })
                task.agent = other.name
                new_result = await other.run(task)
                if new_result.success:
                    task.result = new_result.output
                    self.diagnosis.record_result(task.id, remedy.level, True,
                                                  f"升级到 {other.name}")
                    # 重新走安全审查流程
                    return await self._review_result(task, new_result)
                else:
                    self.diagnosis.record_result(task.id, remedy.level, False,
                                                  f"{other.name} 也失败")
                    return await self._handle_failure(task, new_result, other)
            else:
                return task

        else:
            # L1-L3: 重试、调参、改提示
            task.transition(TaskStatus.RETRYING)
            task.retry_count += 1

            # 等待（如果需要）
            delay = self.diagnosis.get_retry_delay(remedy)
            if delay > 0:
                await asyncio.sleep(delay)

            # 调整超时（如果需要）
            timeout_adj = self.diagnosis.get_timeout_adjustment(remedy)
            if timeout_adj > 0:
                adapter.timeout = min(adapter.timeout + timeout_adj, 600)

            # 生成新提示（如果需要）
            original_prompt = task.prompt
            new_prompt = self.diagnosis.generate_new_prompt(task.prompt, remedy)
            if new_prompt != original_prompt:
                task.prompt = new_prompt
                self.logger.log("task.remprompt", {
                    "task_id": task.id,
                    "original_len": len(original_prompt),
                    "new_len": len(new_prompt),
                })

            self.diagnosis.record_result(task.id, remedy.level, True,
                                          f"重试 #{task.retry_count}")
            return await self.run_task(task)

    async def _review_result(self, task: Task, result: TaskResult) -> Task:
        """对结果进行安全审查（复用 run_task 的审查逻辑）"""
        from core.security import SecurityAction

        task.transition(TaskStatus.REVIEWING)
        security_findings = self.security_gate.check(result)
        text_findings = self.security_gate.check_text(result.output)
        all_findings = security_findings + text_findings

        self.logger.log_security_check(
            task.id, "review",
            [str(f) for f in all_findings]
        )

        if self.security_gate.has_blockers(all_findings):
            approved = await self._request_user_approval(task, all_findings, result)
            if not approved:
                task.error = "用户拒绝了安全审查"
                return task
        else:
            task.transition(TaskStatus.APPROVED)

        await self._write_result(task, result)
        task.transition(TaskStatus.COMPLETED)
        self.dispatcher.record_completion(task.agent or "")
        self.logger.log_task_completed(task.id, True)
        return task

    def _find_alternative_adapter(self, current_name: str, prompt: str) -> BaseAdapter | None:
        """找另一个适配器来升级"""
        for adapter in self.registry.get_all():
            if adapter.name != current_name and adapter.health_check():
                return adapter
        return None

    async def _request_user_approval(
        self,
        task: Task,
        findings: list[SecurityCheckResult],
        result: TaskResult,
    ) -> bool:
        """请求用户审批"""
        task.transition(TaskStatus.AWAITING_USER)
        await self.notifier.send(
            Notification.from_task(NotificationEvent.TASK_AWAITING_APPROVAL, task)
        )

        if self._user_approval_callback:
            decision = await self._user_approval_callback(task, findings, result)
            self.logger.log_user_decision(task.id, decision)
            if decision == ApprovalResult.APPROVED:
                task.transition(TaskStatus.APPROVED)
                self._save_task(task)
                return True
            else:
                task.transition(TaskStatus.REJECTED)
                self._save_task(task)
                return False

        # 默认放行（无回调时自动批准）
        task.transition(TaskStatus.APPROVED)
        return True

    async def _write_result(self, task: Task, result: TaskResult) -> None:
        """将任务结果写入磁盘"""
        work_dir = Path(self.settings.work_dir)
        work_dir.mkdir(parents=True, exist_ok=True)

        # 写结果文件
        result_file = work_dir / f"{task.id}_result.md"
        with open(result_file, "w", encoding="utf-8") as f:
            f.write(f"# Task: {task.id}\n\n")
            f.write(f"**Prompt**: {task.prompt}\n\n")
            f.write(f"**Agent**: {task.agent}\n\n")
            f.write(f"**Status**: {task.status}\n\n")
            f.write(f"---\n\n{result.output}")

        # 写元数据
        meta_file = work_dir / f"{task.id}_meta.json"
        with open(meta_file, "w", encoding="utf-8") as f:
            json.dump(task.to_dict(), f, ensure_ascii=False, indent=2)

    # ── 批量任务 ──────────────────────────────────────

    async def run_batch(
        self,
        prompts: list[str],
        max_concurrent: int = 3,
        progress_callback: callable | None = None,
    ) -> list[Task]:
        """批量执行多个任务（并行，带并发控制）

        Args:
            prompts: 任务描述列表
            max_concurrent: 最大并行数
            progress_callback: 进度回调

        Returns:
            完成后的任务列表
        """
        tasks = [self.create_task(p) for p in prompts]
        self.parallel = ParallelScheduler(max_concurrent=max_concurrent)

        if progress_callback:
            self.parallel.set_progress_callback(progress_callback)

        return await self.parallel.run_batch(tasks, self.run_task)

    # ── 状态查询 ──────────────────────────────────────

    def get_task(self, task_id: str) -> Task | None:
        return self._tasks.get(task_id)

    def list_tasks(self, status: TaskStatus | None = None) -> list[Task]:
        if status:
            return [t for t in self._tasks.values() if t.status == status]
        return list(self._tasks.values())

    def summary(self) -> dict:
        """生成任务汇总"""
        all_tasks = self.list_tasks()
        return {
            "total": len(all_tasks),
            "completed": sum(1 for t in all_tasks if t.status == TaskStatus.COMPLETED),
            "failed": sum(1 for t in all_tasks if t.status == TaskStatus.FAILED),
            "running": sum(1 for t in all_tasks if t.status == TaskStatus.RUNNING),
            "pending": sum(1 for t in all_tasks if t.status == TaskStatus.PENDING),
            "awaiting_user": sum(1 for t in all_tasks if t.status == TaskStatus.AWAITING_USER),
        }