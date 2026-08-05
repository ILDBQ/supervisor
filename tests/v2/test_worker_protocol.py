"""测试 Worker 协议"""

import sys, os
import time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest
from worker.worker_protocol import LeaseManager, Lease, FencingToken


class TestLeaseManager:
    @pytest.fixture
    def mgr(self):
        return LeaseManager(lease_ttl=60.0)

    def test_create_lease(self, mgr):
        lease, token = mgr.create_lease("step1", "attempt1", "worker1")
        assert lease.id is not None
        assert lease.status == "active"
        assert lease.step_id == "step1"
        assert token.generation == 1

    def test_get_lease(self, mgr):
        lease, _ = mgr.create_lease("s1", "a1", "w1")
        loaded = mgr.get_lease(lease.id)
        assert loaded is not None
        assert loaded.id == lease.id

    def test_renew_lease(self, mgr):
        lease, _ = mgr.create_lease("s1", "a1", "w1")
        old_expiry = lease.expires_at
        time.sleep(0.01)
        assert mgr.renew_lease(lease.id)
        assert lease.expires_at > old_expiry

    def test_renew_expired_lease(self, mgr):
        mgr._lease_ttl = -1  # 立即过期
        lease, _ = mgr.create_lease("s1", "a1", "w1")
        assert not mgr.renew_lease(lease.id)
        assert lease.status == "expired"

    def test_release_lease(self, mgr):
        lease, _ = mgr.create_lease("s1", "a1", "w1")
        assert mgr.release_lease(lease.id)
        assert lease.status == "released"

    def test_release_nonexistent(self, mgr):
        assert not mgr.release_lease("nonexistent")

    def test_get_active_leases(self, mgr):
        mgr.create_lease("s1", "a1", "w1")
        mgr.create_lease("s2", "a2", "w1")
        assert len(mgr.get_active_leases()) == 2

    def test_expire_stale_leases(self, mgr):
        mgr._lease_ttl = -1
        mgr.create_lease("s1", "a1", "w1")
        mgr.create_lease("s2", "a2", "w1")
        expired = mgr.expire_stale_leases()
        assert len(expired) == 2
        assert all(l.status == "expired" for l in expired)

    def test_generation_increments(self, mgr):
        _, t1 = mgr.create_lease("s1", "a1", "w1")
        _, t2 = mgr.create_lease("s2", "a2", "w1")
        assert t2.generation > t1.generation

    def test_expired_token(self, mgr):
        token = FencingToken(generation=1, worker_id="w1", timestamp=time.time() - 120)
        assert token.is_expired

    def test_valid_token(self, mgr):
        token = FencingToken(generation=2, worker_id="w1", timestamp=time.time())
        assert token.is_valid(1)
        assert token.is_valid(2)


class TestLease:
    def test_is_expired(self):
        lease = Lease(id="l1", step_id="s1", attempt_id="a1", worker_id="w1",
                       generation=1, expires_at=time.time() - 10)
        assert lease.is_expired

    def test_not_expired(self):
        lease = Lease(id="l1", step_id="s1", attempt_id="a1", worker_id="w1",
                       generation=1, expires_at=time.time() + 60)
        assert not lease.is_expired

    def test_to_dict(self):
        lease = Lease(id="l1", step_id="s1", attempt_id="a1", worker_id="w1",
                       generation=1, status="active")
        d = lease.to_dict()
        assert d["id"] == "l1"
        assert d["status"] == "active"