"""SecurityEnforcer — 共享安全执行服务

Policy Engine + 用户审批 + 授权签发的统一入口。
普通 run 和 DAG 步骤都通过它执行前检查，保证安全语义一致。
"""

from __future__ import annotations

from typing import Any

from core.v2.policy import PolicyEngine, RiskLevel
from core.v2.approval import (
    ApprovalManager, ApprovalRequest, ApprovalDecision, ApprovalStatus,
)


class SecurityEnforcer:
    """执行前安全强制器

    用法:
        enforcer = SecurityEnforcer(approval_handler=my_handler)
        allowed, reason = await enforcer.enforce("sudo rm -rf /", entity_id="step-1")
        if not allowed:
            # 阻断
    """

    def __init__(
        self,
        policy: PolicyEngine | None = None,
        approvals: ApprovalManager | None = None,
        approval_handler: Any = None,
    ):
        self._policy = policy or PolicyEngine()
        self._approvals = approvals or ApprovalManager()
        self._approval_handler = approval_handler

    # ── 检查 ──────────────────────────────────────

    async def enforce(
        self,
        text: str,
        entity_id: str = "",
        action: str = "COMMAND_EXEC",
    ) -> tuple[bool, str]:
        """执行前安全检查

        Args:
            text: 要检查的命令/提示词/输出
            entity_id: 关联的 Step/Attempt ID
            action: 操作类型

        Returns:
            (allowed, reason) — allowed=False 表示应阻断
        """
        result = self._policy.check_command(text)

        # R0-R2: 自动放行（R1/R2 已审计）
        if not result.requires_approval:
            return True, ""

        # R3/R4: 需要审批
        req = self._approvals.create_request(
            attempt_id=entity_id,
            action=action,
            target=text[:150],
            risk_level=result.risk_level.value,
            context="; ".join(v["description"] for v in result.violations),
        )

        if self._approval_handler:
            approved = await self._approval_handler(None, req, result)
            if approved:
                # 签发限定范围授权
                self._policy.create_grant(
                    task_id=entity_id,
                    step_id=entity_id,
                    attempt_id=entity_id,
                    action=action,
                    scope=text[:200],
                    max_uses=result.requires_second_approval and 1 or 3,
                )
                self._approvals.resolve(req.id, ApprovalDecision.APPROVED)
                return True, ""

        # 拒绝或无审批渠道 — 安全默认阻断
        self._approvals.resolve(req.id, ApprovalDecision.REJECTED)
        return False, f"危险操作被阻断 (R{result.risk_level.value}): {text[:80]}"

    # ── 访问器 ────────────────────────────────────

    @property
    def policy(self) -> PolicyEngine:
        return self._policy

    @property
    def approvals(self) -> ApprovalManager:
        return self._approvals

    def set_approval_handler(self, handler: Any) -> None:
        self._approval_handler = handler