"""测试定时任务调度器"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from datetime import datetime, timedelta
from scheduler.scheduler import (
    ScheduleParser, ScheduleStore, TaskScheduler, ScheduledTask,
)


class TestScheduleParser:
    def test_parse_interval(self):
        parsed = ScheduleParser.parse("interval:300")
        assert parsed == ("interval", "300")

    def test_parse_interval_with_space(self):
        parsed = ScheduleParser.parse("interval 300")
        assert parsed == ("interval", "300")

    def test_parse_daily(self):
        parsed = ScheduleParser.parse("daily:09:00")
        assert parsed == ("daily", "09:00")

    def test_parse_daily_single_hour(self):
        parsed = ScheduleParser.parse("daily:9:30")
        assert parsed == ("daily", "09:30")

    def test_parse_weekly(self):
        parsed = ScheduleParser.parse("weekly:1:09:00")
        assert parsed == ("weekly", "1:09:00")
        assert parsed[1] == "1:09:00"

    def test_parse_hourly(self):
        parsed = ScheduleParser.parse("hourly:15")
        assert parsed == ("interval", "900")

    def test_parse_invalid(self):
        assert ScheduleParser.parse("invalid") is None
        assert ScheduleParser.parse("") is None

    def test_compute_next_interval(self):
        dt = ScheduleParser.compute_next("interval", "60")
        assert dt is not None
        assert dt > datetime.now()
        assert (dt - datetime.now()).total_seconds() < 120

    def test_compute_next_daily(self):
        dt = ScheduleParser.compute_next("daily", "23:59")
        assert dt is not None
        assert dt.hour == 23
        assert dt.minute == 59

    def test_describe_interval(self):
        desc = ScheduleParser.describe("interval:300")
        assert "5" in desc or "minute" in desc.lower() or "分钟" in desc

    def test_describe_daily(self):
        desc = ScheduleParser.describe("daily:09:00")
        assert "09:00" in desc

    def test_describe_weekly(self):
        desc = ScheduleParser.describe("weekly:0:10:00")
        assert "10:00" in desc


class TestScheduleStore:
    @pytest.fixture
    def store(self):
        import tempfile
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        s = ScheduleStore(tmp.name)
        yield s
        s._conn.close()
        os.unlink(tmp.name)

    def test_save_and_load(self, store):
        s = ScheduledTask(
            id="test1", prompt="测试", schedule="daily:09:00",
            schedule_type="daily", schedule_value="09:00",
            created_at=datetime.now().isoformat(),
        )
        store.save(s)
        loaded = store.load("test1")
        assert loaded is not None
        assert loaded.prompt == "测试"

    def test_load_all(self, store):
        s1 = ScheduledTask(id="a1", prompt="a", schedule="interval:60",
                           schedule_type="interval", schedule_value="60",
                           created_at=datetime.now().isoformat())
        s2 = ScheduledTask(id="b2", prompt="b", schedule="interval:120",
                           schedule_type="interval", schedule_value="120",
                           created_at=datetime.now().isoformat())
        store.save(s1)
        store.save(s2)
        assert len(store.load_all()) == 2

    def test_delete(self, store):
        s = ScheduledTask(id="del", prompt="del", schedule="interval:60",
                          schedule_type="interval", schedule_value="60",
                          created_at=datetime.now().isoformat())
        store.save(s)
        assert store.load("del") is not None
        store.delete("del")
        assert store.load("del") is None

    def test_load_nonexistent(self, store):
        assert store.load("nonexistent") is None


class TestTaskScheduler:
    @pytest.fixture
    def scheduler(self):
        import tempfile
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        store = ScheduleStore(tmp.name)
        s = TaskScheduler(runner=lambda p: None, store=store)
        yield s
        s.store._conn.close()
        os.unlink(tmp.name)

    def test_add_schedule(self, scheduler):
        s = scheduler.add("测试任务", "interval:300", "每5分钟")
        assert s.id is not None
        assert s.prompt == "测试任务"
        assert s.schedule == "interval:300"
        assert s.enabled is True

    def test_add_invalid_schedule(self, scheduler):
        with pytest.raises(ValueError):
            scheduler.add("测试", "invalid")

    def test_list_schedules(self, scheduler):
        scheduler.add("任务1", "interval:60")
        scheduler.add("任务2", "daily:09:00")
        schedules = scheduler.list()
        assert len(schedules) == 2

    def test_remove_schedule(self, scheduler):
        s = scheduler.add("待删除", "interval:60")
        assert scheduler.remove(s.id) is True
        assert scheduler.remove("nonexistent") is False

    def test_toggle(self, scheduler):
        s = scheduler.add("开关测试", "interval:60")
        assert s.enabled is True
        scheduler.toggle(s.id)
        loaded = scheduler.store.load(s.id)
        assert loaded.enabled is False
        scheduler.toggle(s.id)
        loaded = scheduler.store.load(s.id)
        assert loaded.enabled is True