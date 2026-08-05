"""测试 Policy Engine"""

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest
from core.v2.policy import PolicyEngine, RiskLevel, PolicyAction


class TestPolicyEngine:
    @pytest.fixture
    def engine(self):
        return PolicyEngine()

    def test_allow_safe_command(self, engine):
        result = engine.check_command("ls -la")
        assert result.passed
        assert result.risk_level == RiskLevel.R0_NONE
        assert not result.requires_approval

    def test_r4_block_sudo(self, engine):
        result = engine.check_command("sudo rm -rf /etc")
        assert result.risk_level == RiskLevel.R4_CRITICAL
        assert result.requires_approval
        assert result.requires_second_approval

    def test_r3_block_systemctl(self, engine):
        result = engine.check_command("systemctl restart nginx")
        assert result.risk_level == RiskLevel.R3_HIGH
        assert result.requires_approval

    def test_r2_audit_pip(self, engine):
        result = engine.check_command("pip install requests")
        assert result.risk_level == RiskLevel.R2_MEDIUM

    def test_r1_audit_git(self, engine):
        result = engine.check_command("git checkout main")
        assert result.risk_level == RiskLevel.R1_LOW
        assert result.passed  # R1 自动允许

    def test_multiple_violations(self, engine):
        result = engine.check_command("sudo systemctl restart nginx && pip install")
        assert len(result.violations) >= 2
        # 最高风险为 R4（sudo）
        assert result.risk_level == RiskLevel.R4_CRITICAL

    def test_clean_command_no_violations(self, engine):
        result = engine.check_command("echo hello && python script.py")
        assert result.passed
        assert len(result.violations) == 0

    def test_file_path_allowed(self, engine):
        result = engine.check_file_path(os.path.expanduser("~/supervisor/test.py"))
        assert result.passed

    def test_file_path_blocked(self, engine):
        result = engine.check_file_path("/etc/passwd")
        assert not result.passed
        assert result.requires_approval

    def test_file_path_v2_workspace(self, engine):
        result = engine.check_file_path(os.path.expanduser("~/.supervisor/v2/workspace/task1"))
        assert result.passed


class TestAuthorizationGrant:
    @pytest.fixture
    def engine(self):
        return PolicyEngine()

    def test_create_and_verify(self, engine):
        grant = engine.create_grant(
            task_id="task1", step_id="step1", attempt_id="attempt1",
            action="FILE_WRITE", scope="/home/user/projects",
        )
        assert grant.id is not None
        assert grant.uses_remaining == 1

        # 验证
        assert engine.verify_grant(grant.id, "FILE_WRITE", "/home/user/projects/test.py")
        assert grant.uses_remaining == 0  # 消耗了

    def test_uses_remaining(self, engine):
        grant = engine.create_grant(
            task_id="t1", step_id="s1", attempt_id="a1",
            action="FILE_WRITE", scope="/tmp", max_uses=2,
        )
        assert engine.verify_grant(grant.id, "FILE_WRITE", "/tmp/a.txt")
        assert engine.verify_grant(grant.id, "FILE_WRITE", "/tmp/b.txt")
        # 第三次应失败
        assert not engine.verify_grant(grant.id, "FILE_WRITE", "/tmp/c.txt")

    def test_wrong_action(self, engine):
        grant = engine.create_grant(
            task_id="t1", step_id="s1", attempt_id="a1",
            action="FILE_WRITE", scope="/tmp",
        )
        assert not engine.verify_grant(grant.id, "COMMAND_EXEC", "/tmp/a.txt")

    def test_revoke(self, engine):
        grant = engine.create_grant(
            task_id="t1", step_id="s1", attempt_id="a1",
            action="FILE_WRITE", scope="/tmp",
        )
        assert engine.revoke_grant(grant.id)
        assert not engine.verify_grant(grant.id, "FILE_WRITE", "/tmp/a.txt")

    def test_revoke_nonexistent(self, engine):
        assert not engine.revoke_grant("nonexistent")


class TestRiskLevels:
    def test_risk_order(self):
        assert PolicyEngine._risk_level_index(RiskLevel.R0_NONE) < \
               PolicyEngine._risk_level_index(RiskLevel.R4_CRITICAL)

    def test_all_rules_have_risk(self):
        engine = PolicyEngine()
        for rule in engine.rules:
            assert rule.risk_level in RiskLevel, f"规则缺少风险等级: {rule.pattern}"