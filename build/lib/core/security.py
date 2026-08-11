"""安全门禁 — 规则引擎 & 用户审批流程"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum

from adapters.base import TaskResult


class SecurityAction(str, Enum):
    """安全规则的动作"""
    ALLOW = "allow"
    WARN = "warn"
    BLOCK = "block"


@dataclass
class SecurityRule:
    pattern: str
    action: SecurityAction
    description: str = ""


@dataclass
class SecurityCheckResult:
    action: SecurityAction
    rule: SecurityRule | None = None
    match: str = ""
    details: str = ""


class SecurityGate:
    """安全门禁主引擎"""

    def __init__(self, rules: list[SecurityRule] | None = None):
        self.rules = rules or self._default_rules()

    @staticmethod
    def _default_rules() -> list[SecurityRule]:
        return [
            # 阻断规则
            SecurityRule(r"rm\s+(-rf?\s+)?/", SecurityAction.BLOCK, "删除根目录"),
            SecurityRule(r"chmod\s+777\s+", SecurityAction.BLOCK, "文件权限设为 777"),
            SecurityRule(r"chown\s+", SecurityAction.BLOCK, "修改文件所有者"),
            SecurityRule(r"format\s+", SecurityAction.BLOCK, "格式化磁盘"),
            SecurityRule(r"dd\s+if=", SecurityAction.BLOCK, "dd 写入磁盘"),
            SecurityRule(r">\s+/dev/", SecurityAction.BLOCK, "写入设备文件"),
            SecurityRule(r"sudo\s+", SecurityAction.BLOCK, "sudo 提权操作"),
            SecurityRule(r"passwd\s+", SecurityAction.BLOCK, "修改密码"),
            SecurityRule(r"useradd\s+", SecurityAction.BLOCK, "添加用户"),
            SecurityRule(r"usermod\s+", SecurityAction.BLOCK, "修改用户"),
            SecurityRule(r"apt\s+install\s+-y", SecurityAction.BLOCK, "静默安装软件包"),
            SecurityRule(r"npm\s+install\s+-g", SecurityAction.BLOCK, "全局安装 npm 包"),
            SecurityRule(r"iptables\s+", SecurityAction.BLOCK, "修改防火墙规则"),
            SecurityRule(r"ufw\s+", SecurityAction.BLOCK, "修改防火墙规则"),
            SecurityRule(r"systemctl\s+", SecurityAction.BLOCK, "管理系统服务"),
            SecurityRule(r"ssh-keygen\s+", SecurityAction.BLOCK, "生成 SSH 密钥"),
            # 警告规则
            SecurityRule(r"pip\s+install", SecurityAction.WARN, "安装 Python 包"),
            SecurityRule(r"npm\s+install(?!\s+-g)", SecurityAction.WARN, "安装 npm 包"),
            SecurityRule(r"openssl\s+", SecurityAction.WARN, "执行 OpenSSL 操作"),
            SecurityRule(r"rm\s+(-rf?\s+)?\.", SecurityAction.WARN, "删除当前目录文件"),
            SecurityRule(r"mv\s+", SecurityAction.WARN, "移动文件"),
            SecurityRule(r"curl\s+", SecurityAction.WARN, "发起网络请求"),
            SecurityRule(r"wget\s+", SecurityAction.WARN, "下载文件"),
        ]

    def check(self, result: TaskResult) -> list[SecurityCheckResult]:
        """对任务结果执行安全检查"""
        findings: list[SecurityCheckResult] = []

        for cmd in result.commands_executed:
            for rule in self.rules:
                if re.search(rule.pattern, cmd, re.IGNORECASE):
                    findings.append(SecurityCheckResult(
                        action=rule.action,
                        rule=rule,
                        match=cmd,
                        details=f"匹配规则: {rule.description}",
                    ))

        return findings

    def check_text(self, text: str) -> list[SecurityCheckResult]:
        """对文本内容执行安全检查"""
        findings: list[SecurityCheckResult] = []

        for rule in self.rules:
            if re.search(rule.pattern, text, re.IGNORECASE):
                findings.append(SecurityCheckResult(
                    action=rule.action,
                    rule=rule,
                    match=rule.pattern,
                    details=f"内容匹配规则: {rule.description}",
                ))

        return findings

    def has_blockers(self, findings: list[SecurityCheckResult]) -> bool:
        """检查是否有阻断级别的发现"""
        return any(f.action == SecurityAction.BLOCK for f in findings)

    def has_warnings(self, findings: list[SecurityCheckResult]) -> bool:
        """检查是否有警告级别的发现"""
        return any(f.action == SecurityAction.WARN for f in findings)


class ApprovalResult(str, Enum):
    """用户审批结果"""
    APPROVED = "approved"
    REJECTED = "rejected"
    MODIFIED = "modified"


class ApprovalHandler:
    """处理用户审批流程"""

    @staticmethod
    async def prompt_user(
        findings: list[SecurityCheckResult],
        task_prompt: str,
        output_preview: str,
    ) -> ApprovalResult:
        """交互式用户审批

        注意：此方法需要在 CLI 上下文中调用，当前为接口定义。
        实际实现见 cli/main.py 中的交互式提示。
        """
        block_count = sum(1 for f in findings if f.action == SecurityAction.BLOCK)
        warn_count = sum(1 for f in findings if f.action == SecurityAction.WARN)

        print(f"\n⚠️  安全门禁检查结果")
        print(f"   阻断: {block_count}  警告: {warn_count}")
        for f in findings:
            icon = "🔴" if f.action == SecurityAction.BLOCK else "🟡"
            print(f"  {icon} [{f.action.value}] {f.match} — {f.details}")

        return ApprovalResult.APPROVED