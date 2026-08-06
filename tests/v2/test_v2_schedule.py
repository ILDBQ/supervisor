"""测试 V2 定时任务调度器"""

import sys, os, tempfile
import asyncio
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest
from core.v2.scheduler import V2Scheduler


class TestV2Scheduler:
    @pytest.fixture
    def scheduler(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls = []
            s = V2Scheduler(submit=calls.append, db_path=os.path.join(tmp, "sched.db"))
            try:
                yield s, calls
            finally:
                # 关闭 SQLite 连接，避免 tempdir 清理失败
                try:
                    s._store._local.conn.close()
                except Exception:
                    pass

    def test_add(self, scheduler):
        s, calls = scheduler
        item = s.add("每天检查", "daily:09:00", "状态检查")
        assert item.id is not None
        assert item.prompt == "每天检查"
        assert s.list()  # 非空

    def test_list(self, scheduler):
        s, calls = scheduler
        s.add("任务1", "interval:60")
        s.add("任务2", "daily:08:00")
        assert len(s.list()) == 2

    def test_remove(self, scheduler):
        s, calls = scheduler
        item = s.add("删除我", "interval:60")
        assert s.remove(item.id)
        assert len(s.list()) == 0
        assert not s.remove("nonexistent")

    def test_toggle(self, scheduler):
        s, calls = scheduler
        item = s.add("开关", "interval:60")
        assert item.enabled
        assert s.toggle(item.id)
        loaded = s.list()[0]
        assert not loaded.enabled

    def test_invalid_schedule(self, scheduler):
        s, calls = scheduler
        with pytest.raises(ValueError):
            s.add("无效", "not_a_schedule")

    @pytest.mark.asyncio
    async def test_trigger_submits_task(self):
        """到期时 runner 应提交 V2 任务"""
        with tempfile.TemporaryDirectory() as tmp:
            calls = []
            s = V2Scheduler(submit=calls.append, db_path=os.path.join(tmp, "sched.db"))
            # 创建一个 1 秒内触发的 interval 任务
            item = s.add("触发的任务", "interval:1")
            # 手动把 next_run 设为过去，强制触发
            from datetime import datetime
            item.next_run = datetime.now().isoformat()
            s._store.save(item)

            await s._check()  # 手动跑一次检查
            assert len(calls) == 1
            assert calls[0] == "触发的任务"
            # run_count 应增加
            assert s.list()[0].run_count == 1
            s._store._local.conn.close()

    @pytest.mark.asyncio
    async def test_disabled_not_triggered(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls = []
            s = V2Scheduler(submit=calls.append, db_path=os.path.join(tmp, "sched.db"))
            item = s.add("禁用任务", "interval:1")
            item.enabled = False
            from datetime import datetime
            item.next_run = datetime.now().isoformat()
            s._store.save(item)

            await s._check()
            assert len(calls) == 0  # 禁用的不触发
            s._store._local.conn.close()

    def test_v2_isolated_db(self):
        """V2 调度器用独立数据库"""
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "v2_sched.db")
            s = V2Scheduler(submit=lambda p: None, db_path=db)
            s.add("任务", "interval:60")
            assert os.path.exists(db)  # v2 独立库
            s._store._local.conn.close()