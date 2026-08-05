"""DAG 工作流调度器 — 任务依赖编排、并行分支、条件执行"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4


class DAGError(Exception):
    """DAG 相关错误"""
    pass


@dataclass
class StepResult:
    """单个步骤执行结果"""
    step_id: str
    status: str = "pending"  # pending / running / completed / failed / skipped
    output: str = ""
    error: str = ""
    start_time: str = ""
    end_time: str = ""


@dataclass
class WorkflowRun:
    """工作流运行实例"""
    id: str = ""
    name: str = ""
    status: str = "pending"  # pending / running / completed / failed
    results: dict[str, StepResult] = field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""

    @property
    def progress(self) -> dict:
        total = len(self.results)
        if total == 0:
            return {"total": 0, "completed": 0, "failed": 0, "running": 0, "pct": 0}
        completed = sum(1 for r in self.results.values() if r.status == "completed")
        failed = sum(1 for r in self.results.values() if r.status == "failed")
        running = sum(1 for r in self.results.values() if r.status == "running")
        return {
            "total": total,
            "completed": completed,
            "failed": failed,
            "running": running,
            "pct": round((completed + failed) / total * 100, 1),
        }


@dataclass
class WorkflowDef:
    """工作流定义"""
    name: str
    description: str = ""
    steps: list[dict] = field(default_factory=list)

    def validate(self) -> None:
        """验证工作流定义"""
        if not self.name:
            raise DAGError("工作流名称不能为空")
        if not self.steps:
            raise DAGError("工作流至少需要一个步骤")

        step_ids = set()
        for step in self.steps:
            sid = step.get("id", "")
            if not sid:
                raise DAGError("每个步骤必须有 id")
            if sid in step_ids:
                raise DAGError(f"步骤 id 重复: {sid}")
            step_ids.add(sid)

            deps = step.get("depends_on", [])
            for dep in deps:
                if dep not in step_ids and dep not in [s["id"] for s in self.steps]:
                    raise DAGError(f"步骤 {sid} 依赖了不存在的步骤: {dep}")

        # 检测循环依赖
        self._detect_cycles()

    def _detect_cycles(self) -> None:
        """检测循环依赖"""
        adj = {s["id"]: s.get("depends_on", []) for s in self.steps}
        visited = set()
        path = set()

        def dfs(node):
            if node in path:
                raise DAGError(f"检测到循环依赖，涉及步骤: {node}")
            if node in visited:
                return
            visited.add(node)
            path.add(node)
            for dep in adj.get(node, []):
                dfs(dep)
            path.remove(node)

        for sid in adj:
            dfs(sid)

    def topo_sort(self) -> list[dict]:
        """拓扑排序，返回执行顺序"""
        step_map = {s["id"]: s for s in self.steps}
        visited = set()
        result = []

        def dfs(node_id):
            if node_id in visited:
                return
            visited.add(node_id)
            step = step_map[node_id]
            for dep in step.get("depends_on", []):
                dfs(dep)
            result.append(step)

        for s in self.steps:
            dfs(s["id"])

        return result

    def get_levels(self) -> list[list[dict]]:
        """按层级分组（同层可并行执行）"""
        levels = []
        assigned = set()
        remaining = {s["id"] for s in self.steps}

        while remaining:
            level = []
            newly_assigned = set()
            for s in self.steps:
                if s["id"] not in remaining:
                    continue
                deps = s.get("depends_on", [])
                if all(d in assigned for d in deps):
                    level.append(s)
                    newly_assigned.add(s["id"])
            if not level:
                break  # 防止死循环
            assigned |= newly_assigned
            remaining -= newly_assigned
            levels.append(level)

        return levels

    @staticmethod
    def from_yaml(yaml_str: str) -> "WorkflowDef":
        """从 YAML 字符串加载"""
        import yaml
        data = yaml.safe_load(yaml_str)
        return WorkflowDef(
            name=data.get("name", ""),
            description=data.get("description", ""),
            steps=data.get("steps", []),
        )

    @staticmethod
    def from_dict(data: dict) -> "WorkflowDef":
        return WorkflowDef(
            name=data.get("name", ""),
            description=data.get("description", ""),
            steps=data.get("steps", []),
        )


class DAGScheduler:
    """DAG 工作流调度器"""

    def __init__(self, runner: Callable[[str], Any]):
        self.runner = runner
        self._runs: dict[str, WorkflowRun] = {}

    async def run(self, workflow: WorkflowDef) -> WorkflowRun:
        """执行完整工作流"""
        workflow.validate()

        run = WorkflowRun(
            id=uuid4().hex[:8],
            name=workflow.name,
            status="running",
            created_at=datetime.now().isoformat(),
            results={s["id"]: StepResult(step_id=s["id"]) for s in workflow.steps},
        )
        self._runs[run.id] = run

        levels = workflow.get_levels()
        for level in levels:
            # 同层并行执行
            tasks = []
            for step in level:
                tasks.append(self._run_step(run, step, workflow))
            await asyncio.gather(*tasks)

        # 检查是否有失败
        failed = any(r.status == "failed" for r in run.results.values())
        run.status = "failed" if failed else "completed"
        run.updated_at = datetime.now().isoformat()
        return run

    async def _run_step(
        self, run: WorkflowRun, step: dict, workflow: WorkflowDef
    ) -> None:
        """执行单个步骤"""
        step_id = step["id"]
        prompt = step["prompt"]
        result = run.results[step_id]
        result.status = "running"
        result.start_time = datetime.now().isoformat()

        try:
            # 注入前置步骤的输出
            enriched_prompt = self._enrich_prompt(prompt, step, run)

            # 执行
            output = self.runner(enriched_prompt)

            # 处理异步/同步
            if asyncio.iscoroutine(output):
                output = await output

            result.output = str(output) if output else ""
            result.status = "completed"
        except Exception as e:
            result.error = str(e)
            result.status = "failed"

        result.end_time = datetime.now().isoformat()

    @staticmethod
    def _enrich_prompt(prompt: str, step: dict, run: WorkflowRun) -> str:
        """注入前置步骤的输出到提示词中"""
        deps = step.get("depends_on", [])
        if not deps:
            return prompt

        context_parts = [f"任务: {prompt}\n"]
        for dep_id in deps:
            dep_result = run.results.get(dep_id)
            if dep_result and dep_result.output:
                context_parts.append(
                    f"\n--- 前置步骤 [{dep_id}] 的输出 ---\n{dep_result.output}\n"
                )

        return "\n".join(context_parts)

    def get_run(self, run_id: str) -> WorkflowRun | None:
        return self._runs.get(run_id)

    def list_runs(self) -> list[WorkflowRun]:
        return list(self._runs.values())


# ── YAML 工作流文件支持 ──────────────────────────

def load_workflow(path: str) -> WorkflowDef:
    """从文件加载工作流定义"""
    p = Path(path)
    if not p.exists():
        raise DAGError(f"工作流文件不存在: {path}")

    content = p.read_text(encoding="utf-8")
    if path.endswith((".yaml", ".yml")):
        return WorkflowDef.from_yaml(content)
    elif path.endswith(".json"):
        return WorkflowDef.from_dict(json.loads(content))
    else:
        raise DAGError(f"不支持的文件格式: {path}")