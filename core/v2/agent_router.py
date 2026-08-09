"""Agent Router — 多维调度 + 实际 Agent 接入 + 升级策略"""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ExecutionTier(str, Enum):
    """执行档位"""
    ECONOMY = "economy"      # 成本优先，减少交叉验证
    STANDARD = "standard"    # 成本和质量平衡
    CRITICAL = "critical"    # 强模型优先，增加独立审查


@dataclass
class AgentScore:
    """Agent 评分"""
    agent_name: str
    display_name: str
    score: float
    matched_capabilities: list[str]
    reason: str


@dataclass
class AgentResult:
    """Agent 执行结果"""
    success: bool
    output: str = ""
    error: str = ""
    agent_name: str = ""
    duration: float = 0.0
    tier: str = "standard"


# 专业度权重 (0-1)
SPECIALIZATION: dict[str, dict[str, float]] = {
    "claude_code": {
        "coding": 1.0, "debug": 0.9, "review": 0.8,
        "security": 0.9, "general": 1.0,
    },
    "codex": {
        "coding": 0.8, "review": 1.0, "debug": 0.7,
        "general": 0.6,
    },
    "opencode": {
        "coding": 0.7, "general": 0.9,
    },
    "workbuddy": {
        "coding": 0.5, "debug": 0.6, "review": 0.5,
        "general": 0.5,
    },
}

# 成本权重 (越低越好)
COST_WEIGHTS: dict[str, float] = {
    "claude_code": 0.7,
    "codex": 0.5,
    "opencode": 0.3,
    "workbuddy": 0.4,
}


class AgentRouter:
    """Agent 路由器 — 多维调度 + 升级策略"""

    def __init__(self):
        self._adapters: dict[str, Any] = {}
        self._active_cancel: Any = None  # 当前执行的可取消句柄
        self._performance_history: dict[str, list[bool]] = {}
        self._load_adapters()

    def _load_adapters(self) -> None:
        """加载可用适配器（不修改旧代码）"""
        try:
            from adapters.registry import AdapterRegistry
            registry = AdapterRegistry()
            registry.load_defaults()
            for adapter in registry.get_all():
                caps = [c.name for c in adapter.capabilities]
                self._adapters[adapter.name] = {
                    "instance": adapter,
                    "name": adapter.name,
                    "display_name": adapter.display_name,
                    "capabilities": caps,
                    "timeout": adapter.timeout,
                }
        except Exception as e:
            pass  # 没有适配器时使用内置模拟

        # 确保至少有一个适配器
        if not self._adapters:
            self._adapters["local"] = {
                "name": "local",
                "display_name": "Local (Python)",
                "capabilities": ["general", "coding"],
                "timeout": 300,
            }

    def detect_capabilities(self, goal: str) -> list[str]:
        """从目标中检测所需能力"""
        goal_lower = goal.lower()
        detected = ["general"]

        keywords = {
            "coding": ["写", "编写", "实现", "创建", "开发", "coding", "write",
                       "implement", "create", "develop", "code", "program",
                       "函数", "类", "脚本", "生成", "构建", "build", "generate"],
            "debug": ["调试", "修复", "bug", "错误", "问题", "debug", "fix",
                      "issue", "crash", "异常", "故障", "报错", "error"],
            "review": ["审查", "review", "审计", "检查代码", "code review",
                       "审核", "复查", "检查", "inspect", "audit"],
            "security": ["安全", "security", "漏洞", "vulnerability", "渗透",
                         "审计安全", "cve", "exploit"],
            "test": ["测试", "test", "pytest", "unittest", "测试用例"],
        }

        for cap, kws in keywords.items():
            if any(kw in goal_lower for kw in kws):
                if cap not in detected:
                    detected.append(cap)

        return detected

    def score_adapters(self, capabilities: list[str], tier: ExecutionTier = ExecutionTier.STANDARD) -> list[AgentScore]:
        """评分所有适配器"""
        scores = []

        for name, info in self._adapters.items():
            adapter_caps = info["capabilities"]
            specialization = SPECIALIZATION.get(name, {})

            # 能力匹配
            matched = [c for c in capabilities if c in adapter_caps]
            if not matched and "general" not in adapter_caps:
                continue

            # 专业度评分
            prof_score = 0.0
            for cap in capabilities:
                weight = specialization.get(cap, 0.5)
                if cap in adapter_caps:
                    prof_score += weight

            # 成本调整
            cost = COST_WEIGHTS.get(name, 0.5)
            if tier == ExecutionTier.ECONOMY:
                prof_score -= cost * 0.3
            elif tier == ExecutionTier.CRITICAL:
                prof_score += cost * 0.1  # 关键任务不关心成本

            # 历史表现调整
            history = self._performance_history.get(name, [])
            if history:
                success_rate = sum(1 for r in history if r) / len(history)
                prof_score += success_rate * 0.2

            reason_parts = []
            if matched:
                reason_parts.append(f"能力: {', '.join(matched)}")
            reason_parts.append(f"专业度: {prof_score:.2f}")
            if history:
                reason_parts.append(f"成功率: {sum(1 for r in history if r)}/{len(history)}")

            scores.append(AgentScore(
                agent_name=name,
                display_name=info["display_name"],
                score=round(prof_score, 2),
                matched_capabilities=matched,
                reason=" | ".join(reason_parts),
            ))

        scores.sort(key=lambda x: x.score, reverse=True)
        return scores

    def select_best(self, capabilities: list[str], tier: ExecutionTier = ExecutionTier.STANDARD) -> AgentScore | None:
        """选择最佳适配器"""
        scores = self.score_adapters(capabilities, tier)
        return scores[0] if scores else None

    async def execute(
        self,
        goal: str,
        tier: ExecutionTier = ExecutionTier.STANDARD,
        timeout: int = 300,
    ) -> AgentResult:
        """执行目标，带升级策略"""
        capabilities = self.detect_capabilities(goal)
        scores = self.score_adapters(capabilities, tier)

        if not scores:
            return AgentResult(success=False, error="没有可用的 Agent", tier=tier.value)

        # 按优先级尝试
        last_error = ""
        for score in scores:
            adapter = self._adapters.get(score.agent_name, {}).get("instance")
            from core.task import Task as _Task
            task = _Task(prompt=goal)
            try:
                result = await asyncio.wait_for(
                    self._try_execute(score.agent_name, goal, timeout, task),
                    timeout=timeout,
                )
                if result.success:
                    return result
                last_error = result.error
            except asyncio.TimeoutError:
                # 关键：超时后杀子进程，避免孤儿进程（门槛3 可靠清理）
                if adapter is not None and hasattr(adapter, "cancel"):
                    try:
                        await adapter.cancel(task.id)
                    except Exception:
                        pass
                last_error = f"Agent {score.agent_name} 超时（已清理进程）"
                continue
            finally:
                # 即使成功/失败也确保进程清理
                if adapter is not None and hasattr(adapter, "cancel"):
                    try:
                        await adapter.cancel(task.id)
                    except Exception:
                        pass

        # 全部失败
        return AgentResult(
            success=False,
            error=f"所有 Agent 失败: {last_error}",
            tier=tier.value,
        )

    async def cancel_current(self) -> bool:
        """取消当前正在执行的 Agent 子进程（供跨进程 cancel）

        Returns:
            True 表示有进程被终止；False 表示无活动进程
        """
        cancel_fn = self._active_cancel
        if cancel_fn is None:
            return False
        try:
            result = cancel_fn()
            if asyncio.iscoroutine(result):
                await result
            return True
        except Exception:
            return False

    async def _try_execute(
        self, agent_name: str, goal: str, timeout: int, task=None
    ) -> AgentResult:
        """尝试用指定 Agent 执行"""
        info = self._adapters.get(agent_name)
        if not info:
            return AgentResult(success=False, error=f"Agent {agent_name} 不可用",
                               agent_name=agent_name)

        start_time = time.time()
        try:
            if agent_name == "local":
                # 本地 Python 执行
                from worker.process_wrapper import ProcessWrapper
                wrapper = ProcessWrapper()
                result = await wrapper.run(
                    ["python", "-c", f"print('执行: {goal[:80]}')"],
                    timeout=timeout,
                )
                success = result.returncode == 0
                output = result.stdout
                error = result.stderr
            else:
                # 使用实际适配器
                adapter = info["instance"]
                if task is None:
                    from core.task import Task as _Task
                    task = _Task(prompt=goal)
                # 注册可取消句柄（供跨进程 cancel 杀子进程）
                self._active_cancel = (
                    lambda aid=task.id: adapter.cancel(aid)
                    if hasattr(adapter, "cancel") else None
                )
                try:
                    task_result = await adapter.run(task)
                finally:
                    self._active_cancel = None
                success = task_result.success
                output = task_result.output
                error = task_result.error

            duration = time.time() - start_time

            # 记录历史
            if agent_name not in self._performance_history:
                self._performance_history[agent_name] = []
            self._performance_history[agent_name].append(success)

            return AgentResult(
                success=success,
                output=output,
                error=error,
                agent_name=agent_name,
                duration=duration,
            )

        except Exception as e:
            duration = time.time() - start_time
            return AgentResult(
                success=False,
                error=str(e),
                agent_name=agent_name,
                duration=duration,
            )

    def get_adapter_display_names(self) -> list[dict]:
        """返回可用适配器列表"""
        return [
            {"name": info["name"], "display": info["display_name"],
             "capabilities": info["capabilities"]}
            for info in self._adapters.values()
        ]