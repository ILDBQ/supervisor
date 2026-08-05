"""测试项目长期记忆"""

import sys, os, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest
from core.v2.memory import ProjectMemory, MemoryEntry


class TestProjectMemory:
    @pytest.fixture
    def mem(self):
        with tempfile.TemporaryDirectory() as tmp:
            yield ProjectMemory(project_name="test", data_dir=tmp)

    def test_remember(self, mem):
        entry = mem.remember("decision", "使用 Python 3.11", tags=["tech-stack"])
        assert entry.id is not None
        assert entry.type == "decision"
        assert entry.content == "使用 Python 3.11"

    def test_remember_decision(self, mem):
        entry = mem.remember_decision("使用 FastAPI", importance=4)
        assert entry.type == "decision"
        assert entry.importance == 4

    def test_remember_result(self, mem):
        entry = mem.remember_result("task1", "实现登录", "completed")
        assert entry.type == "task_result"
        assert "completed" in entry.tags

    def test_remember_constraint(self, mem):
        entry = mem.remember_constraint("不能使用外部数据库", importance=5)
        assert entry.type == "constraint"
        assert entry.importance == 5

    def test_recall_all(self, mem):
        mem.remember("decision", "决策1")
        mem.remember("decision", "决策2")
        mem.remember("learning", "经验1")
        results = mem.recall(limit=10)
        assert len(results) == 3

    def test_recall_with_query(self, mem):
        mem.remember("decision", "使用 Python 3.11", tags=["python"])
        mem.remember("decision", "使用 PostgreSQL", tags=["db"])
        results = mem.recall("python")
        assert len(results) == 1
        assert "Python" in results[0].content

    def test_recall_by_tag(self, mem):
        mem.remember("decision", "决策1", tags=["important"])
        mem.remember("decision", "决策2", tags=["minor"])
        results = mem.recall("important")
        assert len(results) == 1

    def test_get_by_type(self, mem):
        mem.remember("decision", "决策1")
        mem.remember("task_result", "结果1")
        mem.remember("learning", "经验1")
        assert len(mem.get_by_type("decision")) == 1
        assert len(mem.get_by_type("task_result")) == 1

    def test_get_by_task(self, mem):
        mem.remember_result("task1", "任务1", "completed")
        mem.remember_result("task2", "任务2", "failed")
        results = mem.get_by_task("task1")
        assert len(results) == 1

    def test_get_important(self, mem):
        mem.remember("decision", "重要决策", importance=5)
        mem.remember("decision", "普通决策", importance=2)
        important = mem.get_important(min_importance=4)
        assert len(important) == 1

    def test_persistence(self):
        tmpdir = tempfile.mkdtemp()
        try:
            mem1 = ProjectMemory(project_name="test", data_dir=tmpdir)
            mem1.remember("decision", "持久化测试")
            # 验证文件已写入
            mem_file = os.path.join(tmpdir, "memory.json")
            assert os.path.exists(mem_file), f"记忆文件不存在: {mem_file}"
            mem2 = ProjectMemory(project_name="test", data_dir=tmpdir)
            results = mem2.recall(limit=10)
            assert len(results) == 1, f"期望 1 条结果，实际 {len(results)}"
            assert results[0].content == "持久化测试"
        finally:
            import shutil
            shutil.rmtree(tmpdir, ignore_errors=True)

    def test_stats(self, mem):
        mem.remember("decision", "d1")
        mem.remember("task_result", "r1")
        stats = mem.stats()
        assert stats["total"] == 2
        assert stats["by_type"]["decision"] == 1

    def test_importance_clamp(self, mem):
        entry = mem.remember("test", "content", importance=10)
        assert entry.importance == 5
        entry2 = mem.remember("test", "content2", importance=0)
        assert entry2.importance == 1


class TestMemoryEntry:
    def test_to_dict(self):
        e = MemoryEntry(id="e1", type="decision", content="test",
                        tags=["tag1"], created_at=1000.0, importance=3)
        d = e.to_dict()
        assert d["id"] == "e1"
        assert d["importance"] == 3