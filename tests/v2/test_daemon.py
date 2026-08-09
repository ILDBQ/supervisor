"""测试 daemon 生命周期 + PID 锁 + 单实例（切片1）"""

import sys, os, json, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest
from control.daemon import DaemonLock, LockInfo


@pytest.fixture
def lock_path():
    with tempfile.TemporaryDirectory() as tmp:
        yield os.path.join(tmp, "control.lock")


class TestDaemonLockAcquire:
    def test_acquire_creates_lock(self, lock_path):
        lock = DaemonLock(lock_path)
        info = lock.acquire(port=8090)
        assert info is not None
        assert info.pid == os.getpid()
        assert info.token  # 有唯一 token
        assert info.port == 8090
        assert os.path.exists(lock_path)
        lock.release()

    def test_token_unique(self, lock_path):
        lock1 = DaemonLock(lock_path)
        i1 = lock1.acquire()
        lock1.release()
        lock2 = DaemonLock(lock_path)
        i2 = lock2.acquire()
        lock2.release()
        assert i1.token != i2.token  # 每次启动 token 不同

    def test_second_acquire_rejected_when_running(self, lock_path):
        """已有 daemon 在跑（同机活 PID）→ 第二次 acquire 返回 None"""
        # 用一个活的 PID（当前测试进程自身）模拟已运行的 daemon
        fake = LockInfo(pid=os.getpid(), token="fake-token",
                        started_at="2026-01-01T00:00:00", port=8000)
        with open(lock_path, "w") as f:
            json.dump(fake.to_dict(), f)

        lock = DaemonLock(lock_path)
        assert lock.is_running() is not None  # 检测到在跑
        assert lock.acquire() is None  # 拒绝抢占
        # 锁未被覆盖
        info = lock.read()
        assert info.token == "fake-token"

    def test_stale_lock_taken_over(self, lock_path):
        """残留锁（PID 已死）→ 新 daemon 接管"""
        fake = LockInfo(pid=99999999, token="stale",  # 不存在的 PID
                        started_at="2026-01-01T00:00:00", port=0)
        with open(lock_path, "w") as f:
            json.dump(fake.to_dict(), f)

        lock = DaemonLock(lock_path)
        assert lock.is_running() is None  # 检测到是残留
        info = lock.acquire(port=8091)
        assert info is not None
        assert info.token != "stale"  # 新 token
        lock.release()


class TestDaemonLockRelease:
    def test_release_removes_lock(self, lock_path):
        lock = DaemonLock(lock_path)
        lock.acquire()
        assert os.path.exists(lock_path)
        lock.release()
        assert not os.path.exists(lock_path)

    def test_release_without_acquire(self, lock_path):
        """未持有时 release 不报错，也不删别人的锁"""
        fake = LockInfo(pid=os.getpid(), token="other", started_at="x", port=0)
        with open(lock_path, "w") as f:
            json.dump(fake.to_dict(), f)
        lock = DaemonLock(lock_path)
        lock.release()  # _held=False，不应删除
        assert os.path.exists(lock_path)


class TestDaemonLockQuery:
    def test_read_missing(self, lock_path):
        lock = DaemonLock(lock_path)
        assert lock.read() is None
        assert lock.is_running() is None

    def test_read_parses(self, lock_path):
        fake = LockInfo(pid=os.getpid(), token="abc", started_at="x", port=8000)
        with open(lock_path, "w") as f:
            json.dump(fake.to_dict(), f)
        lock = DaemonLock(lock_path)
        info = lock.read()
        assert info.pid == os.getpid()
        assert info.token == "abc"

    def test_refresh_port(self, lock_path):
        lock = DaemonLock(lock_path)
        lock.acquire(port=0)
        lock.refresh(port=9000)
        info = lock.read()
        assert info.port == 9000
        lock.release()