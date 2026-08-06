"""V2 DAG 工作流 — 依赖编排，复用 Agent Router 执行

复用 legacy 的 WorkflowDef 解析（纯逻辑），
但步骤执行走 V2 Agent Router，支持并行依赖。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from core.v2.agent_router import AgentRouter, AgentResult, ExecutionTier
from scheduler.dag import WorkflowDef, load_workflow, DAGError


@dataclass
class V2StepResult:
    """V2 工作流步骤结果"""
    step_id: str
    status: str = "pending"  # pending / running / succeeded / failed
    output: str = ""
    error: str = ""
    duration: float = 0.0
    agent: str = ""


class V2DAGScheduler:
    """V2 工作流调度器 — 依赖感知的步骤执行

    与 legacy 的区别：
    - 步骤通过 AgentRouter 执行（真实 Agent）
    - 同层无依赖步骤并行执行
    """

    def __init__(self, router: AgentRouter | None = None):
        self._router = router or AgentRouter()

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
        result.status = "running"

        # 注入前置步骤输出作为上下文
        prompt = self._enrich_prompt(step, results)

        try:
            agent_result = await self._router.execute(prompt, tier=tier, timeout=timeout)
            result.duration = agent_result.duration
            result.agent = agent_result.agent_name
            if agent_result.success:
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
            return {"total": 0, "succeeded": 0, "failed": 0, "running": 0, "pct": 0}
        total = len(results)
        succeeded = sum(1 for r in results.values() if r.status == "succeeded")
        failed = sum(1 for r in results.values() if r.status == "failed")
        running = sum(1 for r in results.values() if r.status == "running")
        return {
            "total": total,
            "succeeded": succeeded,
            "failed": failed,
            "running": running,
            "pct": round((succeeded + failed) / total * 100, 1),
        }