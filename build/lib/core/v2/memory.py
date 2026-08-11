"""项目长期记忆 — 跨会话上下文、决策记录、知识积累"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4


@dataclass
class MemoryEntry:
    """记忆条目"""
    id: str
    type: str  # decision | task_result | constraint | learning | context
    content: str
    tags: list[str] = field(default_factory=list)
    task_id: str = ""
    created_at: float = 0.0
    importance: int = 1  # 1-5

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "type": self.type,
            "content": self.content[:200],
            "tags": self.tags,
            "task_id": self.task_id,
            "created_at": self.created_at,
            "importance": self.importance,
        }


@dataclass
class ProjectState:
    """项目状态快照"""
    goal: str = ""
    status: str = ""
    completed_steps: list[str] = field(default_factory=list)
    active_issues: list[str] = field(default_factory=list)
    last_updated: float = 0.0


class ProjectMemory:
    """项目长期记忆存储"""

    MEMORY_TYPES = {
        "decision": "关键决策",
        "task_result": "任务结果",
        "constraint": "约束条件",
        "learning": "经验教训",
        "context": "项目上下文",
    }

    def __init__(self, project_name: str = "default", data_dir: str | None = None):
        self._project_name = project_name
        self._data_dir = Path(data_dir or os.path.expanduser(f"~/.supervisor/v2/memory/{project_name}"))
        self._data_dir.mkdir(parents=True, exist_ok=True)
        self._entries: list[MemoryEntry] = []
        self._load()

    # ── 写入 ──────────────────────────────────────

    def remember(
        self,
        entry_type: str,
        content: str,
        tags: list[str] | None = None,
        task_id: str = "",
        importance: int = 1,
    ) -> MemoryEntry:
        """记录一条记忆"""
        entry = MemoryEntry(
            id=uuid4().hex[:12],
            type=entry_type,
            content=content,
            tags=tags or [],
            task_id=task_id,
            created_at=time.time(),
            importance=min(max(importance, 1), 5),
        )
        self._entries.append(entry)
        self._save()
        return entry

    def remember_decision(self, decision: str, task_id: str = "", importance: int = 3) -> MemoryEntry:
        """记录关键决策"""
        return self.remember("decision", decision, task_id=task_id, importance=importance)

    def remember_result(self, task_id: str, goal: str, status: str) -> MemoryEntry:
        """记录任务结果"""
        content = f"[{status}] {goal}"
        return self.remember("task_result", content, tags=[status], task_id=task_id, importance=2)

    def remember_constraint(self, constraint: str, importance: int = 4) -> MemoryEntry:
        """记录约束条件"""
        return self.remember("constraint", constraint, importance=importance)

    # ── 查询 ──────────────────────────────────────

    def recall(self, query: str = "", limit: int = 20) -> list[MemoryEntry]:
        """回忆相关记忆"""
        query_lower = query.lower()
        if not query:
            return sorted(self._entries, key=lambda e: e.created_at, reverse=True)[:limit]

        matched = []
        for entry in self._entries:
            score = 0
            # 内容匹配
            if query_lower in entry.content.lower():
                score += 3
            # 标签匹配
            if any(query_lower in tag.lower() for tag in entry.tags):
                score += 2
            # 类型匹配
            if query_lower in entry.type.lower():
                score += 1
            if score > 0:
                matched.append((score, entry))

        matched.sort(key=lambda x: (x[0] * x[1].importance, x[1].created_at), reverse=True)
        return [m[1] for m in matched[:limit]]

    def get_by_type(self, entry_type: str, limit: int = 20) -> list[MemoryEntry]:
        """按类型查询"""
        entries = [e for e in self._entries if e.type == entry_type]
        return sorted(entries, key=lambda e: e.created_at, reverse=True)[:limit]

    def get_by_task(self, task_id: str) -> list[MemoryEntry]:
        """按任务 ID 查询"""
        return [e for e in self._entries if e.task_id == task_id]

    def get_important(self, min_importance: int = 4) -> list[MemoryEntry]:
        """获取重要记忆"""
        return [e for e in self._entries if e.importance >= min_importance]

    # ── 统计 ──────────────────────────────────────

    def stats(self) -> dict:
        return {
            "total": len(self._entries),
            "by_type": {t: sum(1 for e in self._entries if e.type == t)
                       for t in self.MEMORY_TYPES},
            "recent": self._entries[-5:] if self._entries else [],
        }

    # ── 持久化 ───────────────────────────────────

    def _save(self) -> None:
        data = {
            "project": self._project_name,
            "updated_at": time.time(),
            "entries": [e.to_dict() for e in self._entries],
        }
        with open(self._data_dir / "memory.json", "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def _load(self) -> None:
        mem_file = self._data_dir / "memory.json"
        if not mem_file.exists():
            return
        try:
            with open(mem_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            for ed in data.get("entries", []):
                entry = MemoryEntry(
                    id=ed["id"],
                    type=ed["type"],
                    content=ed["content"],
                    tags=ed.get("tags", []),
                    task_id=ed.get("task_id", ""),
                    created_at=ed.get("created_at", 0.0),
                    importance=ed.get("importance", 1),
                )
                self._entries.append(entry)
        except Exception:
            pass