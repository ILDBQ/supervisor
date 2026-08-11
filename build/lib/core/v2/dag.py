"""V2 DAG 工作流 — 依赖编排，走共享安全执行服务

复用 legacy 的 WorkflowDef 解析（纯逻辑）。
每步执行前经 SecurityEnforcer（Policy + 审批）检查，
依赖失败时后续步骤进入 blocked，不执行。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from core.v2.agent_router import AgentRouter, AgentResult, ExecutionTier
from core.v2.security_enforcer import SecurityEnforcer
from scheduler.dag import WorkflowDef, load_workflow, DAGError


@dataclass
class V2StepResult:
    """V2 工作流步骤结果"""
    step_id: str
    status: str = "pending"  # pending / running / succeeded / failed / blocked
    output: str = ""
    error: str = ""
    duration: float = 0.0
    agent: str = ""


class V2DAGScheduler:
    """V2 工作流调度器 — 依赖感知 + 安全强制

    与 legacy 的区别：
    - 每步经 SecurityEnforcer（Policy + 审批）执行前检查
    - 依赖失败时后续步骤 blocked，不执行
    - 同层无依赖步骤并行执行
    """

    def __init__(
        self,
        router: AgentRouter | None = None,
        security: SecurityEnforcer | None = None,
    ):
        self._router = router or AgentRouter()
        self._security = security or SecurityEnforcer()

    async def run(
        self,
        workflow: WorkflowDef,
        tier: ExecutionTier = ExecutionTier.STANDARD,
        timeout: int = 300,
    ) -> dict[str, V2StepResult]:
        """执行工作流，返回 {step_id: result}"""
        workflow.validate()
        levels = workflow.get_levels()

        results: dict[str, V2StepResult] = {
            s["id"]: V2StepResult(step_id=s["id"]) for s in workflow.steps
        }

        for level in levels:
            # 同层并行执行
            await asyncio.gather(*[
                self._run_step(step, results, tier, timeout) for step in level
            ])

        return results

    async def _run_step(
        self,
        step: dict,
        results: dict[str, V2StepResult],
        tier: ExecutionTier,
        timeout: int,
    ) -> None:
        """执行单个步骤"""
        step_id = step["id"]
        result = results[step_id]

        # 依赖阻断：任何必要依赖失败/被阻断，本步不执行
        deps = step.get("depends_on", [])
        blocked_deps = [
            d for d in deps
            if results.get(d) and results[d].status in ("failed", "blocked")
        ]
        if blocked_deps:
            result.status = "blocked"
            result.error = f"依赖步骤 {', '.join(d for d in deps if results.get(d) and results[d].status in ('failed','blocked'))} 失败，本步被阻断"
            return

        result.status = "running"

        # 注入前置步骤输出作为上下文
        prompt = self._enrich_prompt(step, results)

        # 执行前安全检查（Policy + 审批）
        allowed, reason = await self._security.enforce(prompt, entity_id=step_id)
        if not allowed:
            result.status = "blocked"
            result.error = reason
            return

        try:
            agent_result = await self._router.execute(prompt, tier=tier, timeout=timeout)
            result.duration = agent_result.duration
            result.agent = agent_result.agent_name
            if agent_result.success:
                # 执行后检查输出
                allowed, reason = await self._security.enforce(
                    agent_result.output, entity_id=step_id
                )
                if not allowed:
                    result.status = "blocked"
                    result.error = f"输出含危险操作被阻断: {reason}"
                    return
                result.output = agent_result.output
                result.status = "succeeded"
            else:
                result.error = agent_result.error
                result.status = "failed"
        except Exception as e:
            result.error = str(e)
            result.status = "failed"

    @staticmethod
    def _enrich_prompt(step: dict, results: dict[str, V2StepResult]) -> str:
        """把前置步骤输出注入到提示词"""
        prompt = step["prompt"]
        deps = step.get("depends_on", [])
        if not deps:
            return prompt

        context = [f"任务: {prompt}\n"]
        for dep_id in deps:
            dep = results.get(dep_id)
            if dep and dep.output:
                context.append(f"\n--- 前置步骤 [{dep_id}] 输出 ---\n{dep.output}\n")
        return "\n".join(context)

    def get_progress(self, results: dict[str, V2StepResult]) -> dict:
        """工作流进度统计"""
        if not results:
            return {"total": 0, "succeeded": 0, "failed": 0, "blocked": 0, "pct": 0}
        total = len(results)
        succeeded = sum(1 for r in results.values() if r.status == "succeeded")
        failed = sum(1 for r in results.values() if r.status == "failed")
        blocked = sum(1 for r in results.values() if r.status == "blocked")
        done = succeeded + failed + blocked
        return {
            "total": total,
            "succeeded": succeeded,
            "failed": failed,
            "blocked": blocked,
            "pct": round(done / total * 100, 1),
        }