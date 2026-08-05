"""WorkBuddy 适配器 — 多模式深度集成

WorkBuddy（代号 Forge）是一个桌面 AI 编码 Agent。
支持三种集成模式:
  - mcp: 通过 MCP 协议直接通信
  - file: 通过 workspace 文件系统交互
  - task: 通过 task JSON 文件提交

自动检测可用模式，优雅降级。
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

from adapters.base import BaseAdapter, Capability, TaskResult
from core.task import Task


class WorkBuddyAdapter(BaseAdapter):
    name = "workbuddy"
    display_name = "WorkBuddy (Forge)"
    capabilities = [
        Capability("coding", "编写代码"),
        Capability("debug", "调试代码"),
        Capability("review", "代码审查"),
        Capability("general", "通用任务"),
    ]
    timeout = 600  # 10 分钟，WorkBuddy 可能较慢

    def __init__(
        self,
        workspace_dir: str | None = None,
        workbuddy_dir: str | None = None,
        mcp_url: str | None = None,
        poll_interval: float = 2.0,
    ):
        super().__init__()
        self._wb_dir = workbuddy_dir or self._find_workbuddy_dir()
        self._workspace_dir = workspace_dir or self._find_workspace()
        self._mcp_url = mcp_url or "http://127.0.0.1:51552/mcp"
        self._poll_interval = poll_interval
        self._mode = self._detect_mode()

    # ── 路径检测 ──────────────────────────────────

    @staticmethod
    def _find_workbuddy_dir() -> str:
        home = os.path.expanduser("~")
        candidates = [
            os.path.join(home, ".workbuddy"),
        ]
        for p in candidates:
            if os.path.exists(p):
                return p
        return candidates[0]

    @staticmethod
    def _find_workspace() -> str:
        home = os.path.expanduser("~")
        candidates = [
            os.path.join(home, ".workbuddy", "workspace"),
            os.path.join(home, "WorkBuddy"),
        ]
        for p in candidates:
            if os.path.exists(p):
                return p
        return candidates[0]

    # ── 模式检测 ──────────────────────────────────

    def _detect_mode(self) -> str:
        """自动检测可用的集成模式"""
        # 1. MCP 模式（最高优先级）
        if self._check_mcp_available():
            return "mcp"

        # 2. 文件模式
        if os.path.exists(self._workspace_dir):
            return "file"

        # 3. Task 文件模式
        tasks_dir = os.path.join(self._wb_dir, "workspace")
        if os.path.exists(tasks_dir):
            return "task"

        return "file"  # 兜底

    def _check_mcp_available(self) -> bool:
        try:
            import httpx
            r = httpx.post(
                self._mcp_url,
                json={"jsonrpc": "2.0", "id": 1, "method": "listTools", "params": {}},
                timeout=3,
            )
            # 即使返回 401，也说明服务器在运行
            return r.status_code < 500
        except Exception:
            return False

    # ── 主执行入口 ──────────────────────────────────

    async def run(self, task: Task) -> TaskResult:
        # 检查工作目录
        if not os.path.exists(self._wb_dir):
            return TaskResult(
                success=False,
                error=f"WorkBuddy 目录不存在: {self._wb_dir}",
            )

        # 根据模式执行
        if self._mode == "mcp":
            return await self._run_mcp(task)
        elif self._mode == "task":
            return await self._run_task_file(task)
        else:
            return await self._run_file(task)

    # ── 模式 1: MCP 协议 ──────────────────────────

    async def _run_mcp(self, task: Task) -> TaskResult:
        """通过 MCP 协议提交任务"""
        try:
            import httpx

            request_id = str(uuid.uuid4())[:8]
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                # 调用工具执行任务
                payload = {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "method": "tools/call",
                    "params": {
                        "name": "execute_task",
                        "arguments": {
                            "prompt": task.prompt,
                            "source": "supervisor",
                        },
                    },
                }
                r = await client.post(self._mcp_url, json=payload)
                if r.status_code == 200:
                    data = r.json()
                    return TaskResult(
                        success=True,
                        output=json.dumps(data, ensure_ascii=False, indent=2),
                        raw_output=r.text,
                    )
                elif r.status_code == 401:
                    # MCP 需要认证，降级到文件模式
                    self._mode = "file"
                    return await self._run_file(task)
                else:
                    return TaskResult(
                        success=False,
                        error=f"MCP 请求失败: HTTP {r.status_code}",
                        raw_output=r.text,
                    )
        except Exception as e:
            return TaskResult(
                success=False,
                error=f"MCP 通信异常: {e}",
            )

    # ── 模式 2: 文件监听 ──────────────────────────

    async def _run_file(self, task: Task) -> TaskResult:
        """通过 workspace 文件监听模式交互"""
        session_dir = Path(self._workspace_dir) / "sessions" / task.id
        session_dir.mkdir(parents=True, exist_ok=True)

        prompt_file = session_dir / "prompt.txt"
        result_file = session_dir / "result.json"
        meta_file = session_dir / "meta.json"

        # 写入任务文件
        prompt_file.write_text(task.prompt, encoding="utf-8")
        meta_file.write_text(
            json.dumps({
                "id": task.id,
                "source": "supervisor",
                "created_at": time.time(),
                "prompt": task.prompt[:200],
            }, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        # 也在 workspace 根目录创建一个 task 文件（兼容模式）
        task_file = Path(self._workspace_dir) / f"task_{task.id[:8]}.json"
        task_file.write_text(
            json.dumps({
                "id": task.id[:8],
                "prompt": task.prompt,
                "source": "supervisor",
                "created_at": time.time(),
            }, ensure_ascii=False),
            encoding="utf-8",
        )

        # 轮询等待结果
        deadline = time.time() + self.timeout
        while time.time() < deadline:
            if result_file.exists():
                data = json.loads(result_file.read_text("utf-8"))
                output = data.get("output", data.get("result", ""))

                # 清理文件
                for f in [prompt_file, result_file, meta_file, task_file]:
                    if f.exists():
                        f.unlink()
                try:
                    session_dir.rmdir()
                except OSError:
                    pass

                return TaskResult(
                    success=data.get("success", True),
                    output=str(output),
                    error=data.get("error", ""),
                    raw_output=json.dumps(data, ensure_ascii=False),
                )

            await asyncio.sleep(self._poll_interval)

        return TaskResult(
            success=False,
            error=(
                f"WorkBuddy 处理超时 (>{self.timeout}s)\n"
                f"任务已保存到: {prompt_file}"
            ),
        )

    # ── 模式 3: Task 文件模式 ─────────────────────

    async def _run_task_file(self, task: Task) -> TaskResult:
        """通过 task JSON 文件提交任务"""
        tasks_dir = Path(self._wb_dir) / "workspace"
        tasks_dir.mkdir(parents=True, exist_ok=True)

        task_file = tasks_dir / f"task_{task.id[:8]}.json"
        result_file = tasks_dir / f"result_{task.id[:8]}.json"

        # 写入任务
        task_file.write_text(
            json.dumps({
                "id": task.id[:8],
                "prompt": task.prompt,
                "source": "supervisor",
                "created_at": time.time(),
            }, ensure_ascii=False),
            encoding="utf-8",
        )

        # 轮询结果
        deadline = time.time() + self.timeout
        while time.time() < deadline:
            if result_file.exists():
                data = json.loads(result_file.read_text("utf-8"))
                task_file.unlink(missing_ok=True)
                result_file.unlink(missing_ok=True)
                return TaskResult(
                    success=data.get("success", True),
                    output=data.get("output", data.get("result", "")),
                    error=data.get("error", ""),
                    raw_output=json.dumps(data, ensure_ascii=False),
                )
            await asyncio.sleep(self._poll_interval)

        return TaskResult(
            success=False,
            error=f"WorkBuddy 处理超时 (>{self.timeout}s)",
        )

    # ── 增强方法 ──────────────────────────────────

    def get_soul_context(self) -> dict:
        """读取 WorkBuddy 的 SOUL.md 和 USER.md 作为上下文"""
        context = {}
        for fname in ["SOUL.md", "USER.md", "IDENTITY.md"]:
            path = Path(self._wb_dir) / fname
            if path.exists():
                content = path.read_text("utf-8")
                # 只取前 500 字符
                context[fname] = content[:500]
        return context

    def is_running(self) -> bool:
        """检查 WorkBuddy 进程是否在运行"""
        try:
            result = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq WorkBuddy.exe"],
                capture_output=True, text=True, timeout=5,
            )
            return "WorkBuddy.exe" in result.stdout
        except Exception:
            return False

    # ── 健康检查 ──────────────────────────────────

    async def health_check(self) -> bool:
        checks = []

        # 1. 目录存在
        checks.append(os.path.exists(self._wb_dir))

        # 2. 进程运行
        checks.append(self.is_running())

        # 3. MCP 可用
        if self._mcp_url:
            try:
                import httpx
                r = httpx.post(
                    self._mcp_url,
                    json={"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {}},
                    timeout=3,
                )
                checks.append(r.status_code < 500)
            except Exception:
                checks.append(False)

        # 至少通过 1 项检查即认为可用
        return any(checks) if checks else False

    def __repr__(self) -> str:
        return (
            f"<WorkBuddyAdapter mode={self._mode} "
            f"running={self.is_running()} "
            f"workspace={self._workspace_dir}>"
        )