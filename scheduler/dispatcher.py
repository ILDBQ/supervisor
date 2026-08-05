"""任务调度器 — 加权评分 + 负载均衡 + 专业度匹配"""

from __future__ import annotations

from dataclasses import dataclass

from config.settings import Settings
from adapters.registry import AdapterRegistry
from adapters.base import BaseAdapter


@dataclass
class MatchResult:
    """匹配结果"""
    adapter: BaseAdapter
    score: float
    matched_capabilities: list[str]
    reason: str


class Dispatcher:
    """任务调度器：加权评分 + 负载均衡 + 专业度匹配"""

    # 默认专业度权重 (0-1)，可由配置覆盖
    DEFAULT_SPECIALIZATION: dict[str, dict[str, float]] = {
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
            "coding": 0.5, "general": 0.5,
        },
    }

    def __init__(
        self,
        registry: AdapterRegistry,
        settings: Settings | None = None,
    ):
        self.registry = registry
        self.settings = settings or Settings.get_instance()
        # 负载跟踪：每个工具当前运行的任务数
        self._load: dict[str, int] = {}

    def select_adapter(self, task_prompt: str) -> BaseAdapter | None:
        """根据任务描述选择最合适的适配器

        评分策略：
        1. 能力匹配分：检测到的能力中，适配器覆盖了多少
        2. 专业度加分：适配器在该能力上的专业度权重
        3. 负载减分：正在运行的任务越多，分数越低
        4. 优先级加分：配置的优先级越高，分数越高
        """
        capabilities = self._detect_capabilities(task_prompt)
        enabled_tools = self.settings.get_enabled_tools()
        enabled_names = {name for name, _ in enabled_tools}

        candidates: list[MatchResult] = []

        for adapter in self.registry.get_all():
            if adapter.name not in enabled_names:
                continue

            score, matched_caps, reason = self._score_adapter(
                adapter, capabilities
            )
            candidates.append(MatchResult(
                adapter=adapter,
                score=score,
                matched_capabilities=matched_caps,
                reason=reason,
            ))

        if not candidates:
            return None

        # 按分数降序排列
        candidates.sort(key=lambda x: x.score, reverse=True)

        # 如果最高分 > 0，返回它
        best = candidates[0]
        if best.score > 0:
            return best.adapter

        # 所有工具分数都 ≤ 0，返回第一个启用的
        for name, _ in enabled_tools:
            adapter = self.registry.get(name)
            if adapter:
                return adapter
        return None

    def select_adapter_with_details(self, task_prompt: str) -> MatchResult | None:
        """选择适配器并返回详细匹配信息（用于展示）"""
        capabilities = self._detect_capabilities(task_prompt)
        enabled_tools = self.settings.get_enabled_tools()
        enabled_names = {name for name, _ in enabled_tools}

        candidates: list[MatchResult] = []

        for adapter in self.registry.get_all():
            if adapter.name not in enabled_names:
                continue

            score, matched_caps, reason = self._score_adapter(
                adapter, capabilities
            )
            candidates.append(MatchResult(
                adapter=adapter,
                score=score,
                matched_capabilities=matched_caps,
                reason=reason,
            ))

        if not candidates:
            return None

        candidates.sort(key=lambda x: x.score, reverse=True)
        return candidates[0] if candidates[0].score > 0 else None

    def _score_adapter(
        self,
        adapter: BaseAdapter,
        capabilities: list[str],
    ) -> tuple[float, list[str], str]:
        """计算适配器在给定能力上的综合评分

        评分策略：
        - 基础匹配分：每个匹配能力 +1.0
        - 专业度加分：基于 specialization 权重的额外加分
        - 精准度加分：工具能力集越接近任务需求，加分越多
        - 负载减分：每有一个运行中任务 -0.5
        - 优先级微调：仅作为平局时的细调
        """
        adapter_caps = {c.name for c in adapter.capabilities}
        tool_config = self.settings.get_tool_config(adapter.name)
        specialization = self.DEFAULT_SPECIALIZATION.get(adapter.name, {})

        # 匹配检测
        matched = [c for c in capabilities if c in adapter_caps]
        if not matched and "general" not in adapter_caps:
            return (-1.0, [], "不匹配任何能力")

        # 1. 基础匹配分 + 专业度加分
        match_score = 0.0
        for cap in capabilities:
            if cap in adapter_caps:
                match_score += 1.0  # 基础分
                # 专业度加分 (0~0.5)
                spec_weight = specialization.get(cap, 0.5)
                match_score += spec_weight * 0.5

        # 2. 精准度加分
        # 如果工具的能力集与任务需求高度匹配（没有多余能力），加分
        task_cap_set = set(capabilities)
        extra_caps = adapter_caps - task_cap_set - {"general"}
        if not extra_caps:
            match_score += 0.5  # 精准匹配加分

        # 3. 负载减分
        current_load = self._load.get(adapter.name, 0)
        load_penalty = current_load * 0.5

        # 4. 优先级微调（仅作平局时的细调）
        priority = tool_config.get("priority", 99)
        priority_bonus = (100 - priority) * 0.02

        # 综合评分
        final_score = match_score - load_penalty + priority_bonus

        # 原因说明
        parts = []
        if matched:
            parts.append(f"匹配: {', '.join(matched)}")
        if current_load > 0:
            parts.append(f"负载: {current_load}")
        if not extra_caps:
            parts.append("精准匹配")
        parts.append(f"优先级: {priority}")

        return (round(final_score, 2), matched, " | ".join(parts))

    def record_assignment(self, adapter_name: str) -> None:
        """记录任务分配，用于负载跟踪"""
        self._load[adapter_name] = self._load.get(adapter_name, 0) + 1

    def record_completion(self, adapter_name: str) -> None:
        """记录任务完成，释放负载"""
        current = self._load.get(adapter_name, 0)
        if current > 0:
            self._load[adapter_name] = current - 1

    def get_load_report(self) -> dict[str, int]:
        """获取各工具的负载报告"""
        return dict(self._load)

    @staticmethod
    def _detect_capabilities(prompt: str) -> list[str]:
        """从任务描述中检测所需能力"""
        prompt_lower = prompt.lower()

        detected = ["general"]  # 通用能力兜底

        # 编码相关
        code_keywords = [
            "写", "编写", "实现", "创建", "开发", "coding", "write", "implement",
            "create", "develop", "code", "program", "函数", "类", "脚本",
            "生成", "构建", "build", "generate",
        ]
        if any(kw in prompt_lower for kw in code_keywords):
            detected.append("coding")

        # 调试相关
        debug_keywords = [
            "调试", "修复", "bug", "错误", "问题", "debug", "fix", "issue",
            "crash", "异常", "故障", "报错", "error", "traceback",
        ]
        if any(kw in prompt_lower for kw in debug_keywords):
            detected.append("debug")

        # 审查相关
        review_keywords = [
            "审查", "review", "审计", "检查代码", "code review",
            "审核", "复查", "检查", "inspect", "audit",
        ]
        if any(kw in prompt_lower for kw in review_keywords):
            detected.append("review")

        # 安全相关
        security_keywords = [
            "安全", "security", "漏洞", "vulnerability", "渗透",
            "审计安全", "security audit", "cve", "exploit",
        ]
        if any(kw in prompt_lower for kw in security_keywords):
            detected.append("security")

        # 去重，保持检测顺序
        seen = set()
        result = []
        for cap in detected:
            if cap not in seen:
                seen.add(cap)
                result.append(cap)
        return result