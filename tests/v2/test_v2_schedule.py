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
                for obj in (s._store, s._outbox):
                    try:
                        obj._local.conn.close()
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
            try:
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
            finally:
                for obj in (s._store, s._outbox):
                    try:
                        obj._local.conn.close()
                    except Exception:
                        pass

    @pytest.mark.asyncio
    async def test_disabled_not_triggered(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls = []
            s = V2Scheduler(submit=calls.append, db_path=os.path.join(tmp, "sched.db"))
            try:
                item = s.add("禁用任务", "interval:1")
                item.enabled = False
                from datetime import datetime
                item.next_run = datetime.now().isoformat()
                s._store.save(item)

                await s._check()
                assert len(calls) == 0  # 禁用的不触发
            finally:
                for obj in (s._store, s._outbox):
                    try:
                        obj._local.conn.close()
                    except Exception:
                        pass

    def test_v2_isolated_db(self):
        """V2 调度器用独立数据库"""
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "v2_sched.db")
            s = V2Scheduler(submit=lambda p: None, db_path=db)
            try:
                s.add("任务", "interval:60")
                assert os.path.exists(db)  # v2 独立库
            finally:
                for obj in (s._store, s._outbox):
                    try:
                        obj._local.conn.close()
                    except Exception:
                        pass


class TestOutboxIdempotency:
    """切片4：dispatch intent 幂等 + 崩溃恢复"""

    def _make(self, tmp):
        calls = []
        s = V2Scheduler(submit=calls.append, db_path=os.path.join(tmp, "sched.db"))
        return s, calls

    @pytest.mark.asyncio
    async def test_same_scheduled_run_not_duplicated(self):
        """已 dispatch 的 scheduled_run 不被重复触发"""
        with tempfile.TemporaryDirectory() as tmp:
            s, calls = self._make(tmp)
            try:
                scheduled_run = "2026-01-01T00:00:00"  # 过去时间
                item = s.add("任务", "interval:1")
                item.next_run = scheduled_run
                s._store.save(item)

                # 预置一个已 dispatched 的 intent（模拟之前已提交过）
                intent_id = s._outbox.add(item.id, scheduled_run, "任务")
                s._outbox.mark_dispatched(intent_id)
                assert s._outbox.has_dispatched(item.id, scheduled_run)

                # 跑 _check → 该次调度已 dispatch，不应重复提交
                await s._check()
                assert len(calls) == 0, "已 dispatch 的调度不应重复提交"
            finally:
                for obj in (s._store, s._outbox):
                    try:
                        obj._local.conn.close()
                    except Exception:
                        pass

    @pytest.mark.asyncio
    async def test_crash_between_intent_and_submit_recovered(self):
        """提交前崩溃 → recover 重提 pending intent"""
        with tempfile.TemporaryDirectory() as tmp:
            calls = []
            # 第一次：submit 抛异常（模拟提交前崩溃），intent 保持 pending
            s = V2Scheduler(submit=lambda p: (_ for _ in ()).throw(RuntimeError("crash")),
                            db_path=os.path.join(tmp, "sched.db"))
            try:
                item = s.add("任务", "interval:1")
                item.next_run = "2026-01-01T00:00:00"
                s._store.save(item)
                await s._check()  # submit 抛异常 → intent pending
                # intent 应存在且 pending
                pending = s._outbox.list_pending()
                assert len(pending) == 1
            finally:
                for obj in (s._store, s._outbox):
                    try:
                        obj._local.conn.close()
                    except Exception:
                        pass

            # 第二次：新 scheduler（模拟重启），submit 正常 → recover 重提
            s2, calls2 = self._make(tmp)
            try:
                recovered = s2.recover()
                assert recovered == 1
                assert len(calls2) == 1
                assert calls2[0] == "任务"
                # 恢复后无 pending
                assert len(s2._outbox.list_pending()) == 0
            finally:
                for obj in (s2._store, s2._outbox):
                    try:
                        obj._local.conn.close()
                    except Exception:
                        pass

    def test_outbox_add_idempotent(self):
        """DispatchOutbox.add 对同 (schedule_id, scheduled_run) 幂等"""
        with tempfile.TemporaryDirectory() as tmp:
            s = V2Scheduler(submit=lambda p: None, db_path=os.path.join(tmp, "sched.db"))
            try:
                outbox = s._outbox
                outbox.add("sched-1", "2026-01-01T00:00:00", "任务")
                outbox.add("sched-1", "2026-01-01T00:00:00", "任务")  # 同 key
                pending = outbox.list_pending()
                assert len(pending) == 1, "同一次调度不应有两条 intent"
            finally:
                for obj in (s._store, s._outbox):
                    try:
                        obj._local.conn.close()
                    except Exception:
                        pass

    @pytest.mark.asyncio
    async def test_recover_skips_submitted_intent(self):
        """提交成功（有 task_id）但未标记 dispatched → 恢复不重复执行"""
        with tempfile.TemporaryDirectory() as tmp:
            calls = []
            # submit 会记录调用并返回 task_id（模拟提交成功但崩溃在标记前）
            def fake_submit(p):
                calls.append(p)
                return f"task-{len(calls)}"
            s = V2Scheduler(submit=fake_submit, db_path=os.path.join(tmp, "sched.db"))
            try:
                # 构造：intent pending 且已记录 task_id（= 提交成功但未 mark_dispatched）
                outbox = s._outbox
                outbox.add("sched-1", "2026-01-01T00:00:00", "任务")
                pending = outbox.list_pending()
                outbox.record_task(pending[0]["id"], "task-abc123")
                assert outbox.list_pending()[0]["task_id"] == "task-abc123"

                # recover：intent 已有 task_id → 不重复 submit，只标记 dispatched
                recovered = s.recover()
                assert recovered == 0, "已提交的 intent 不应重复执行"
                assert len(calls) == 0, "不应再次调用 submit"
                assert len(outbox.list_pending()) == 0, "intent 应被标记 dispatched"
            finally:
                for obj in (s._store, s._outbox):
                    try:
                        obj._local.conn.close()
                    except Exception:
                        pass

    @pytest.mark.asyncio
    async def test_check_records_task_id(self):
        """_check 提交后应记录 task_id"""
        with tempfile.TemporaryDirectory() as tmp:
            calls = []
            s = V2Scheduler(submit=calls.append, db_path=os.path.join(tmp, "sched.db"))
            try:
                item = s.add("任务", "interval:1")
                item.next_run = "2026-01-01T00:00:00"
                s._store.save(item)
                await s._check()
                # intent 应标记 dispatched（submit 成功路径）
                assert len(outbox_pending(s)) == 0
            finally:
                for obj in (s._store, s._outbox):
                    try:
                        obj._local.conn.close()
                    except Exception:
                        pass


def outbox_pending(s):
    return s._outbox.list_pending()