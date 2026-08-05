"""测试 Worker 管理器"""

import sys, os
import time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import tempfile
import pytest
from worker.worker_manager import WorkerManager, WorkerInfo, WorkerStats


class TestWorkerManager:
    @pytest.fixture
    def mgr(self):
        with tempfile.TemporaryDirectory() as tmp:
            yield WorkerManager(data_dir=tmp)

    def test_register_local(self, mgr):
        info = mgr.register_local(name="test-worker")
        assert info.id is not None
        assert info.name == "test-worker"
        assert info.status == "online"
        assert info.last_heartbeat > 0

    def test_local_worker_property(self, mgr):
        mgr.register_local("local-1")
        assert mgr.local_worker is not None
        assert mgr.local_worker.name == "local-1"

    def test_get_worker(self, mgr):
        info = mgr.register_local("get-test")
        loaded = mgr.get_worker(info.id)
        assert loaded is not None
        assert loaded.id == info.id

    def test_get_nonexistent(self, mgr):
        assert mgr.get_worker("nonexistent") is None

    def test_list_workers(self, mgr):
        mgr.register_local("w1")
        mgr.register_local("w2", capabilities=["test"])
        workers = mgr.list_workers()
        # 第二次注册会覆盖第一次，因为 register_local 替换 local_worker
        assert len(workers) <= 2

    def test_available_workers(self, mgr):
        info = mgr.register_local("avail")
        available = mgr.get_available_workers()
        assert len(available) >= 1
        assert info.id in [w.id for w in available]

    def test_busy_worker_not_available(self, mgr):
        info = mgr.register_local("busy")
        # 分配任务直到满载
        for _ in range(info.max_concurrent):
            mgr.record_assignment(info.id)
        available = mgr.get_available_workers()
        assert info.id not in [w.id for w in available]

    def test_record_assignment(self, mgr):
        info = mgr.register_local("load-test")
        assert mgr.record_assignment(info.id)
        assert mgr.get_worker(info.id).current_load == 1

    def test_record_completion(self, mgr):
        info = mgr.register_local("comp-test")
        mgr.record_assignment(info.id)
        mgr.record_assignment(info.id)
        assert mgr.get_worker(info.id).current_load == 2
        mgr.record_completion(info.id)
        assert mgr.get_worker(info.id).current_load == 1

    def test_record_nonexistent(self, mgr):
        assert not mgr.record_assignment("nonexistent")
        assert not mgr.record_completion("nonexistent")

    def test_stats(self, mgr):
        mgr.register_local("stats-test")
        stats = mgr.get_stats()
        assert stats.total >= 1
        assert stats.online >= 1

    def test_persistence(self, mgr):
        info = mgr.register_local("persist-test")
        # 创建新的管理器从同一目录加载
        mgr2 = WorkerManager(data_dir=mgr._data_dir)
        mgr2.load_state()
        loaded = mgr2.get_worker(info.id)
        assert loaded is not None
        assert loaded.id == info.id
        assert loaded.name == "persist-test"


class TestWorkerInfo:
    def test_defaults(self):
        w = WorkerInfo(id="test", name="test")
        assert w.status == "offline"
        assert w.worker_type == "local"
        assert w.max_concurrent == 3

    def test_to_dict(self):
        w = WorkerInfo(id="t1", name="worker1", status="online", last_heartbeat=1000.0)
        d = w.to_dict()
        assert d["id"] == "t1"
        assert d["status"] == "online"
        assert d["max_concurrent"] == 3

    def test_healthy(self):
        w = WorkerInfo(id="t1", name="t1", status="online", last_heartbeat=time.time() - 5)
        assert w.is_healthy

    def test_unhealthy(self):
        w = WorkerInfo(id="t1", name="t1", status="online", last_heartbeat=time.time() - 60)
        assert not w.is_healthy


class TestWorkerStats:
    def test_defaults(self):
        s = WorkerStats()
        assert s.total == 0
        assert s.online == 0

    def test_counts(self):
        s = WorkerStats(total=5, online=3, offline=1, busy=1)
        assert s.total == 5
        assert s.online == 3