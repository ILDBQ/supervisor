"""测试安全门禁集成 — 执行前审批 + 执行后扫描"""

import sys, os, tempfile
import asyncio
from types import SimpleNamespace
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest
from core.v2.runtime import V2Runtime
from core.v2.agent_router import AgentRouter, AgentResult, AgentScore, ExecutionTier


class MockRouter(AgentRouter):
    """可配置的 Mock Router — 记录是否被调用"""
    def __init__(self, success=True, output="安全输出", fail_output=""):
        super().__init__()
        self._success = success
        self._output = output
        self.called = 0

    def select_best(self, caps, tier=ExecutionTier.STANDARD):
        return AgentScore("mock", "Mock", 1.0, list(caps), "mock")

    async def execute(self, goal, tier=ExecutionTier.STANDARD, timeout=300):
        self.called += 1
        return AgentResult(
            success=self._success, output=self._output,
            agent_name="mock", duration=0.01, tier=tier.value,
        )


class TestSecurityIntegration:
    @pytest.mark.asyncio
    async def test_safe_goal_executes(self):
        """安全目标：无需审批，直接执行"""
        router = MockRouter(output="正常结果")
        with tempfile.TemporaryDirectory() as tmp:
            rt = V2Runtime(v2_dir=tmp, router=router)
            result = await rt.run("写一个 Python 函数", timeout=10)
            assert result.status == "ready_for_review"
            assert router.called == 3  # 3 个 step 各调用一次

    @pytest.mark.asyncio
    async def test_dangerous_goal_blocked_without_approval(self):
        """危险目标：无审批渠道时必须阻断，且不调用 Agent"""
        router = MockRouter(output="不应执行")
        with tempfile.TemporaryDirectory() as tmp:
            rt = V2Runtime(v2_dir=tmp, router=router)
            result = await rt.run("执行 sudo rm -rf /etc", timeout=10)
            assert result.status == "failed"
            assert router.called == 0  # 危险目标被阻断，Agent 未被调用
            # stderr 应包含安全拦截信息
            for step in result.steps:
                assert step["stderr"] != ""

    @pytest.mark.asyncio
    async def test_dangerous_goal_approved_executes(self):
        """危险目标：审批通过后执行"""
        router = MockRouter(output="已批准的执行")
        approvals = []
        with tempfile.TemporaryDirectory() as tmp:
            rt = V2Runtime(v2_dir=tmp, router=router)

            async def approver(attempt, req, check):
                approvals.append(req.risk_level)
                return True  # 批准

            rt.set_approval_handler(approver)
            result = await rt.run("执行 sudo rm -rf /etc", timeout=10)
            assert result.status == "ready_for_review"
            assert router.called >= 1  # 审批通过后 Agent 确实执行了
            assert len(approvals) >= 1  # 确实触发了审批

    @pytest.mark.asyncio
    async def test_dangerous_goal_rejected_stops(self):
        """危险目标：审批被拒绝则停止"""
        router = MockRouter(output="不应执行")
        with tempfile.TemporaryDirectory() as tmp:
            rt = V2Runtime(v2_dir=tmp, router=router)

            async def rejector(attempt, req, check):
                return False  # 拒绝

            rt.set_approval_handler(rejector)
            result = await rt.run("sudo rm -rf /etc", timeout=10)
            assert result.status == "failed"
            assert router.called == 0  # 拒绝后不执行

    @pytest.mark.asyncio
    async def test_dangerous_output_blocked(self):
        """执行后输出含危险命令：即使 Agent 成功，也被拦截"""
        router = MockRouter(output="建议执行: sudo systemctl restart nginx")
        with tempfile.TemporaryDirectory() as tmp:
            rt = V2Runtime(v2_dir=tmp, router=router)
            result = await rt.run("写一个部署脚本", timeout=10)
            assert result.status == "failed"  # 输出危险内容 → 失败
            assert router.called == 3  # 3 个 step 产出都被拦截

    @pytest.mark.asyncio
    async def test_approval_denied_without_handler(self):
        """无审批渠道时，安全默认：阻断"""
        router = MockRouter(output="x")
        with tempfile.TemporaryDirectory() as tmp:
            rt = V2Runtime(v2_dir=tmp, router=router)
            # 不设置 approval_handler
            result = await rt.run("iptables -A INPUT -j DROP", timeout=10)
            assert result.status == "failed"
            assert router.called == 0

    @pytest.mark.asyncio
    async def test_safe_output_executes(self):
        """安全输出：正常完成"""
        router = MockRouter(output="普通代码输出")
        with tempfile.TemporaryDirectory() as tmp:
            rt = V2Runtime(v2_dir=tmp, router=router)
            result = await rt.run("写一个函数", timeout=10)
            assert result.status == "ready_for_review"