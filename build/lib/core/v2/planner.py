"""Planner — 自动生成多步骤 Plan"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from core.v2.models import Plan, Step, Task
from core.v2.state_machine import StepStatus, TaskStatus


@dataclass
class PlannerResult:
    """规划结果"""
    plan: Plan
    steps: list[Step]
    rationale: str


class Planner:
    """规划器 — 根据目标生成多步骤 Plan"""

    # 能力关键词 → 标签映射
    CAPABILITY_KEYWORDS: dict[str, list[str]] = {
        "coding": ["写", "编写", "实现", "创建", "开发", "coding", "write",
                    "implement", "create", "develop", "code", "program",
                    "函数", "类", "脚本", "生成", "构建", "build", "generate"],
        "debug": ["调试", "修复", "bug", "错误", "问题", "debug", "fix",
                   "issue", "crash", "异常", "故障", "报错", "error"],
        "review": ["审查", "review", "审计", "检查代码", "code review",
                    "审核", "复查", "检查", "inspect", "audit"],
        "security": ["安全", "security", "漏洞", "vulnerability", "渗透",
                      "审计安全", "cve", "exploit"],
        "test": ["测试", "test", "单元测试", "pytest", "unittest", "测试用例"],
        "deploy": ["部署", "deploy", "发布", "release", "上线", "production"],
        "document": ["文档", "文档", "documentation", "doc", "README", "说明"],
        "refactor": ["重构", "refactor", "重构", "优化", "optimize", "clean"],
    }

    def create_plan(self, task: Task) -> PlannerResult:
        """根据 Task 目标生成 Plan"""
        goal = task.goal

        # 检测所需能力
        capabilities = self._detect_capabilities(goal)

        # 生成步骤
        steps = self._generate_steps(goal, capabilities)

        # 创建 Plan
        plan = Plan(
            task_id=task.id,
            version=1,
            status="active",
            steps=steps,
            rationale=f"检测到能力: {', '.join(capabilities)}，生成 {len(steps)} 个步骤",
        )

        # 关联 Plan ID 到 Step
        for s in steps:
            s.plan_id = plan.id

        return PlannerResult(
            plan=plan,
            steps=steps,
            rationale=plan.rationale,
        )

    def _detect_capabilities(self, goal: str) -> list[str]:
        """从目标中检测所需能力"""
        goal_lower = goal.lower()
        detected = ["general"]

        for cap, keywords in self.CAPABILITY_KEYWORDS.items():
            if any(kw in goal_lower for kw in keywords):
                if cap not in detected:
                    detected.append(cap)

        return detected

    def _generate_steps(self, goal: str, capabilities: list[str]) -> list[Step]:
        """根据能力和目标生成步骤序列"""
        steps = []

        has_coding = "coding" in capabilities
        has_test = "test" in capabilities
        has_security = "security" in capabilities
        has_review = "review" in capabilities
        has_debug = "debug" in capabilities
        has_doc = "document" in capabilities
        has_refactor = "refactor" in capabilities

        # 步骤 1: Plan（总是存在）
        steps.append(Step(
            label="plan",
            goal=f"分析目标并制定实施方案: {goal[:100]}",
            required_capabilities=["general"],
            acceptance=["计划已制定"],
        ))

        # 步骤 2: 代码编写（如果涉及编码）
        if has_coding or has_refactor:
            steps.append(Step(
                label="code",
                goal=f"编写代码实现: {goal[:100]}",
                required_capabilities=["coding"],
                depends_on=["plan"],
                acceptance=["代码已编写", "无语法错误"],
            ))

        # 步骤 3: 测试（如果涉及编码或测试）
        if has_coding or has_test:
            steps.append(Step(
                label="test",
                goal=f"编写并运行测试: {goal[:100]}",
                required_capabilities=["test"],
                depends_on=["code"] if (has_coding or has_refactor) else ["plan"],
                acceptance=["测试通过"],
            ))

        # 步骤 4: 安全审查（如果涉及安全）
        if has_security:
            steps.append(Step(
                label="security-review",
                goal=f"安全审计: {goal[:100]}",
                required_capabilities=["security"],
                depends_on=["code"] if (has_coding or has_refactor) else ["plan"],
                acceptance=["未发现高危漏洞"],
            ))

        # 步骤 5: 调试（如果涉及调试）
        if has_debug:
            dep = [s.label for s in steps if s.label in ("test", "code", "security-review")]
            steps.append(Step(
                label="debug",
                goal=f"调试修复: {goal[:100]}",
                required_capabilities=["debug"],
                depends_on=dep if dep else ["plan"],
                acceptance=["问题已修复"],
            ))

        # 步骤 6: 审查（如果涉及 review，且还没有 review 步骤）
        if has_review and not any(s.label == "code-review" for s in steps):
            dep = [s.label for s in steps if s.label != "plan"]
            steps.append(Step(
                label="code-review",
                goal=f"代码审查: {goal[:100]}",
                required_capabilities=["review"],
                depends_on=dep if dep else ["plan"],
                acceptance=["审查通过"],
            ))

        # 步骤 7: 文档（如果涉及文档）
        if has_doc:
            dep = [s.label for s in steps if s.label != "plan"]
            steps.append(Step(
                label="document",
                goal=f"编写文档: {goal[:100]}",
                required_capabilities=["document"],
                depends_on=dep if dep else ["plan"],
                acceptance=["文档已编写"],
            ))

        # 如果没有特殊能力，只有 plan 步骤
        if len(steps) == 1:
            steps.append(Step(
                label="execute",
                goal=goal[:200],
                required_capabilities=["general"],
                depends_on=["plan"],
                acceptance=["目标已达成"],
            ))

        return steps