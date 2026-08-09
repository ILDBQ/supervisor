"""Policy Engine — 执行前检查 + 风险等级 (R0-R4)"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class RiskLevel(str, Enum):
    """风险等级"""
    R0_NONE = "R0"       # 自动允许
    R1_LOW = "R1"        # 自动允许并审计
    R2_MEDIUM = "R2"     # 按项目策略
    R3_HIGH = "R3"       # 必须审批
    R4_CRITICAL = "R4"   # 必须审批并二次确认


class PolicyAction(str, Enum):
    """策略动作"""
    ALLOW = "allow"
    AUDIT = "audit"
    ASK_APPROVAL = "ask_approval"
    BLOCK = "block"


@dataclass
class PolicyRule:
    """策略规则"""
    pattern: str           # 匹配模式（正则或路径前缀）
    risk_level: RiskLevel
    description: str = ""
    action: PolicyAction = PolicyAction.ASK_APPROVAL
    _compiled: Any = None

    def __post_init__(self):
        self._compiled = re.compile(self.pattern, re.IGNORECASE)

    def matches(self, text: str) -> bool:
        return bool(self._compiled.search(text))


@dataclass
class CheckResult:
    """策略检查结果"""
    passed: bool
    risk_level: RiskLevel = RiskLevel.R0_NONE
    violations: list[dict] = field(default_factory=list)
    requires_approval: bool = False
    requires_second_approval: bool = False


@dataclass
class AuthorizationGrant:
    """授权许可"""
    id: str = ""
    task_id: str = ""
    step_id: str = ""
    attempt_id: str = ""
    worker_id: str = ""
    action: str = ""
    target_scope: str = ""
    valid_until: float = 0.0
    max_uses: int = 1
    uses_remaining: int = 1
    created_at: float = 0.0
    revoked: bool = False


class PolicyEngine:
    """策略引擎 — 执行前检查 + 风险判断"""

    # 默认规则
    DEFAULT_RULES: list[PolicyRule] = [
        # R4: 必须审批并二次确认
        PolicyRule(r"rm\s+(-rf?\s+)?/[/~]", RiskLevel.R4_CRITICAL, "删除根目录或家目录"),
        PolicyRule(r"sudo\s+", RiskLevel.R4_CRITICAL, "sudo 提权操作"),
        PolicyRule(r"chmod\s+777\s+", RiskLevel.R4_CRITICAL, "文件权限设为 777"),
        PolicyRule(r"dd\s+if=", RiskLevel.R4_CRITICAL, "dd 写入磁盘"),
        PolicyRule(r"format\s+", RiskLevel.R4_CRITICAL, "格式化磁盘"),
        PolicyRule(r"passwd\s+", RiskLevel.R4_CRITICAL, "修改密码"),
        PolicyRule(r"useradd\s+|usermod\s+", RiskLevel.R4_CRITICAL, "管理用户"),
        PolicyRule(r"iptables\s+|ufw\s+", RiskLevel.R4_CRITICAL, "修改防火墙"),

        # R3: 必须审批
        PolicyRule(r"systemctl\s+(restart|stop|start)", RiskLevel.R3_HIGH, "管理系统服务"),
        PolicyRule(r"curl\s+.*\|\s*(bash|sh)", RiskLevel.R3_HIGH, "curl 管道到 shell"),
        PolicyRule(r"wget\s+.*\|\s*(bash|sh)", RiskLevel.R3_HIGH, "wget 管道到 shell"),
        PolicyRule(r">\s+/dev/", RiskLevel.R3_HIGH, "写入设备文件"),
        PolicyRule(r"apt\s+install\s+-y", RiskLevel.R3_HIGH, "静默安装软件包"),
        PolicyRule(r"npm\s+install\s+-g", RiskLevel.R3_HIGH, "全局安装 npm 包"),
        PolicyRule(r"ssh-keygen\s+", RiskLevel.R3_HIGH, "生成 SSH 密钥"),
        PolicyRule(r"openssl\s+", RiskLevel.R3_HIGH, "执行 OpenSSL 操作"),

        # R2: 按项目策略
        PolicyRule(r"pip\s+install", RiskLevel.R2_MEDIUM, "安装 Python 包"),
        PolicyRule(r"npm\s+install", RiskLevel.R2_MEDIUM, "安装 npm 包"),
        PolicyRule(r"git\s+push", RiskLevel.R2_MEDIUM, "推送代码到远程"),
        PolicyRule(r"git\s+reset\s+--hard", RiskLevel.R2_MEDIUM, "硬重置 Git 仓库"),
        PolicyRule(r"rm\s+(-rf?\s+)?\.", RiskLevel.R2_MEDIUM, "删除当前目录文件"),

        # R1: 自动允许并审计
        PolicyRule(r"git\s+checkout", RiskLevel.R1_LOW, "切换分支"),
        PolicyRule(r"git\s+commit", RiskLevel.R1_LOW, "提交代码"),
        PolicyRule(r"git\s+add", RiskLevel.R1_LOW, "暂存文件"),
        PolicyRule(r"mkdir\s+", RiskLevel.R1_LOW, "创建目录"),
        PolicyRule(r"touch\s+", RiskLevel.R1_LOW, "创建文件"),
        PolicyRule(r"mv\s+", RiskLevel.R1_LOW, "移动文件"),
        PolicyRule(r"cp\s+", RiskLevel.R1_LOW, "复制文件"),

        # ── Windows 规则 ──
        # R4: 系统级破坏
        PolicyRule(r"diskpart\s+|format\s+\w:", RiskLevel.R4_CRITICAL, "Windows 磁盘操作"),
        PolicyRule(r"net\s+user\s+|net\s+localgroup\s+|net\s+user\b", RiskLevel.R4_CRITICAL, "Windows 用户管理"),
        PolicyRule(r"reg\s+add\s+HKLM", RiskLevel.R4_CRITICAL, "修改注册表 HKLM"),
        PolicyRule(r"sc\s+(create|delete)\s+", RiskLevel.R4_CRITICAL, "创建/删除 Windows 服务"),
        PolicyRule(r"shutdown\s+/[rfs]", RiskLevel.R4_CRITICAL, "Windows 关机/重启"),

        # R3: 强破坏性操作
        PolicyRule(r"Remove-Item\s+.*-Recurse", RiskLevel.R3_HIGH, "PowerShell 递归删除"),
        PolicyRule(r"Remove-Item\s+.*-Force", RiskLevel.R3_HIGH, "PowerShell 强制删除"),
        PolicyRule(r"rmdir\s+/s", RiskLevel.R3_HIGH, "递归删除目录"),
        PolicyRule(r"del\s+/[fq]", RiskLevel.R3_HIGH, "强制删除文件"),
        PolicyRule(r"taskkill\s+/f", RiskLevel.R3_HIGH, "强制终止进程"),
        PolicyRule(r"Stop-Process\s+.*-Force", RiskLevel.R3_HIGH, "PowerShell 强制终止进程"),
        PolicyRule(r"icacls\s+|takeown\s+", RiskLevel.R3_HIGH, "修改文件权限/所有权"),
        PolicyRule(r"powershell\s+.*-EncodedCommand", RiskLevel.R3_HIGH, "PowerShell 编码命令"),

        # R2: 需注意
        PolicyRule(r"Remove-Item\s+", RiskLevel.R2_MEDIUM, "PowerShell 删除"),
        PolicyRule(r"rmdir\s+|rd\s+", RiskLevel.R2_MEDIUM, "删除目录"),
        PolicyRule(r"del\s+", RiskLevel.R2_MEDIUM, "删除文件"),
        PolicyRule(r"taskkill\s+|Stop-Process\s+", RiskLevel.R2_MEDIUM, "终止进程"),
        PolicyRule(r"reg\s+add\s+HKCU", RiskLevel.R2_MEDIUM, "修改注册表 HKCU"),
    ]

    # 允许的路径前缀
    ALLOWED_PATH_PREFIXES = [
        str(Path.home() / "supervisor"),
        str(Path.home() / "projects"),
        str(Path.home() / "Desktop"),
        str(Path.home() / "Documents"),
        str(Path.home() / ".supervisor"),
    ]

    def __init__(self, rules: list[PolicyRule] | None = None):
        self.rules = rules or self.DEFAULT_RULES
        self._grants: dict[str, AuthorizationGrant] = {}

    # ── 检查 ──────────────────────────────────────

    def check_command(self, command: str) -> CheckResult:
        """检查命令是否允许执行"""
        violations = []
        highest_risk = RiskLevel.R0_NONE

        for rule in self.rules:
            if rule.matches(command):
                violations.append({
                    "rule": rule.pattern,
                    "risk": rule.risk_level.value,
                    "description": rule.description,
                    "action": rule.action.value,
                    "matched": command,
                })
                if self._risk_level_index(rule.risk_level) > self._risk_level_index(highest_risk):
                    highest_risk = rule.risk_level

        requires_approval = highest_risk in (RiskLevel.R3_HIGH, RiskLevel.R4_CRITICAL)
        requires_second = highest_risk == RiskLevel.R4_CRITICAL

        return CheckResult(
            passed=len(violations) == 0 or highest_risk == RiskLevel.R1_LOW,
            risk_level=highest_risk,
            violations=violations,
            requires_approval=requires_approval,
            requires_second_approval=requires_second,
        )

    def check_file_path(self, path: str) -> CheckResult:
        """检查文件路径是否在允许范围内"""
        abs_path = str(Path(path).resolve())
        for prefix in self.ALLOWED_PATH_PREFIXES:
            if abs_path.startswith(prefix):
                return CheckResult(passed=True, risk_level=RiskLevel.R0_NONE)

        # 检查是否在 v2 工作区内
        v2_workspace = str(Path.home() / ".supervisor" / "v2" / "workspace")
        if abs_path.startswith(v2_workspace):
            return CheckResult(passed=True, risk_level=RiskLevel.R0_NONE)

        return CheckResult(
            passed=False,
            risk_level=RiskLevel.R3_HIGH,
            violations=[{
                "rule": "path_outside_allowed",
                "risk": "R3",
                "description": f"路径不在允许范围内: {path}",
                "action": "ask_approval",
                "matched": path,
            }],
            requires_approval=True,
        )

    def check_output(self, text: str) -> CheckResult:
        """检查输出内容是否包含风险操作"""
        return self.check_command(text)

    # ── 授权管理 ──────────────────────────────────

    def create_grant(
        self,
        task_id: str,
        step_id: str,
        attempt_id: str,
        action: str,
        scope: str,
        max_uses: int = 1,
        ttl: float = 300.0,
    ) -> AuthorizationGrant:
        """创建授权许可"""
        import time
        import uuid
        grant = AuthorizationGrant(
            id=uuid.uuid4().hex[:12],
            task_id=task_id,
            step_id=step_id,
            attempt_id=attempt_id,
            worker_id="local",
            action=action,
            target_scope=scope,
            valid_until=time.time() + ttl,
            max_uses=max_uses,
            uses_remaining=max_uses,
            created_at=time.time(),
        )
        self._grants[grant.id] = grant
        return grant

    def verify_grant(self, grant_id: str, action: str, target: str) -> bool:
        """验证授权是否有效"""
        import time
        grant = self._grants.get(grant_id)
        if not grant:
            return False
        if grant.revoked:
            return False
        if time.time() > grant.valid_until:
            return False
        if grant.uses_remaining <= 0:
            return False
        if grant.action != action:
            return False
        # 检查 scope
        if target not in grant.target_scope and not target.startswith(grant.target_scope):
            return False
        # 消耗一次使用
        grant.uses_remaining -= 1
        return True

    def revoke_grant(self, grant_id: str) -> bool:
        """撤销授权"""
        grant = self._grants.get(grant_id)
        if not grant:
            return False
        grant.revoked = True
        return True

    # ── 工具 ──────────────────────────────────────

    @staticmethod
    def _risk_level_index(level: RiskLevel) -> int:
        mapping = {
            RiskLevel.R0_NONE: 0,
            RiskLevel.R1_LOW: 1,
            RiskLevel.R2_MEDIUM: 2,
            RiskLevel.R3_HIGH: 3,
            RiskLevel.R4_CRITICAL: 4,
        }
        return mapping.get(level, 0)