"""测试审批流程"""

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest
from core.v2.approval import (
    ApprovalManager, ApprovalRequest, ApprovalDecision, ApprovalStatus,
)


class TestApprovalManager:
    @pytest.fixture
    def mgr(self):
        return ApprovalManager()

    def test_create_request(self, mgr):
        req = mgr.create_request(
            attempt_id="a1", action="FILE_WRITE",
            target="/etc/nginx/nginx.conf", risk_level="R3",
            context="修改 Nginx 配置",
        )
        assert req.id is not None
        assert req.status == ApprovalStatus.PENDING
        assert req.action == "FILE_WRITE"

    def test_get_request(self, mgr):
        req = mgr.create_request(attempt_id="a1", action="COMMAND", target="sudo", risk_level="R4")
        loaded = mgr.get_request(req.id)
        assert loaded is not None
        assert loaded.id == req.id

    def test_get_nonexistent(self, mgr):
        assert mgr.get_request("nonexistent") is None

    def test_get_pending_requests(self, mgr):
        mgr.create_request(attempt_id="a1", action="FILE_WRITE", target="/etc", risk_level="R3")
        mgr.create_request(attempt_id="a2", action="FILE_WRITE", target="/home", risk_level="R2")
        assert len(mgr.get_pending_requests()) == 2

    def test_approve(self, mgr):
        req = mgr.create_request(attempt_id="a1", action="COMMAND", target="sudo", risk_level="R4")
        assert mgr.resolve(req.id, ApprovalDecision.APPROVED)
        loaded = mgr.get_request(req.id)
        assert loaded.status == ApprovalStatus.APPROVED
        assert loaded.decision == ApprovalDecision.APPROVED

    def test_reject(self, mgr):
        req = mgr.create_request(attempt_id="a1", action="FILE_WRITE", target="/etc", risk_level="R3")
        assert mgr.resolve(req.id, ApprovalDecision.REJECTED)
        loaded = mgr.get_request(req.id)
        assert loaded.status == ApprovalStatus.REJECTED
        assert loaded.decision == ApprovalDecision.REJECTED

    def test_resolve_already_resolved(self, mgr):
        req = mgr.create_request(attempt_id="a1", action="COMMAND", target="sudo", risk_level="R4")
        mgr.resolve(req.id, ApprovalDecision.APPROVED)
        # 再次 resolve 应失败
        assert not mgr.resolve(req.id, ApprovalDecision.REJECTED)

    def test_resolve_nonexistent(self, mgr):
        assert not mgr.resolve("nonexistent", ApprovalDecision.APPROVED)

    def test_pending_count(self, mgr):
        assert mgr.pending_count() == 0
        mgr.create_request(attempt_id="a1", action="COMMAND", target="sudo", risk_level="R4")
        assert mgr.pending_count() == 1
        mgr.resolve(list(mgr._requests.keys())[0], ApprovalDecision.APPROVED)
        assert mgr.pending_count() == 0


class TestApprovalRequest:
    def test_to_dict(self):
        req = ApprovalRequest(
            id="req1", attempt_id="a1", action="FILE_WRITE",
            target="/etc/passwd", risk_level="R4", context="危险操作",
            status=ApprovalStatus.PENDING,
        )
        d = req.to_dict()
        assert d["id"] == "req1"
        assert d["action"] == "FILE_WRITE"
        assert d["risk_level"] == "R4"

    def test_default_status(self):
        req = ApprovalRequest(id="r1", attempt_id="a1", action="COMMAND", target="ls", risk_level="R0")
        assert req.status == ApprovalStatus.PENDING