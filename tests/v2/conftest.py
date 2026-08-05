"""v2 测试共享工具 — Mock Router 防止测试调用真实 Agent"""

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest

from core.v2.agent_router import AgentRouter, AgentResult, AgentScore, ExecutionTier


class MockRouter(AgentRouter):
    """Mock Agent Router — 不调用真实 Agent，快速返回成功结果"""

    def __init__(self, success: bool = True, output: str = "mock output"):
        super().__init__()
        self._success = success
        self._fixed_output = output
        self.executed_goals = []

    def select_best(self, capabilities, tier=ExecutionTier.STANDARD):
        return AgentScore(
            agent_name="mock",
            display_name="Mock Agent",
            score=1.0,
            matched_capabilities=list(capabilities),
            reason="mock for tests",
        )

    async def execute(self, goal, tier=ExecutionTier.STANDARD, timeout=300):
        self.executed_goals.append(goal)
        return AgentResult(
            success=self._success,
            output=self._fixed_output,
            error="" if self._success else "mock failure",
            agent_name="mock",
            duration=0.01,
            tier=tier.value,
        )


@pytest.fixture
def mock_router():
    """提供成功返回的 Mock Router"""
    return MockRouter(success=True, output="mock output")


@pytest.fixture
def failing_mock_router():
    """提供失败返回的 Mock Router"""
    return MockRouter(success=False, output="", error="mock failure")