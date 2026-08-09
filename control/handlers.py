"""daemon 处理器注册 — 把 runtime 能力绑定到 IPC server

daemon 和测试共用此函数，保证注册逻辑单一来源。
"""

from __future__ import annotations

import asyncio
import os
from typing import Any


def register_runtime_handlers(server, runtime, stop_event: asyncio.Event | None = None) -> None:
    """在 ControlServer 上注册所有 runtime 相关处理器

    Args:
        server: ControlServer 实例
        runtime: V2Runtime（或 mock）
        stop_event: 可选，daemon.shutdown 会设置它
    """
    # 基础
    def handle_ping(params):
        return {"pong": True, "pid": os.getpid()}

    def handle_shutdown(params):
        if stop_event is not None:
            stop_event.set()
        return {"shutting_down": True}

    # 任务（切片2）
    def handle_submit(params):
        goal = params.get("goal", "")
        if not goal:
            raise ValueError("goal 不能为空")
        task_id = runtime.submit(goal, timeout=int(params.get("timeout", 300)))
        return {"task_id": task_id}

    def handle_status(params):
        task_id = params.get("task_id", "")
        task = runtime.load_task(task_id)
        if not task:
            raise ValueError(f"任务不存在: {task_id}")
        return task.to_dict()

    def handle_list(params):
        limit = int(params.get("limit", 50))
        return [t.to_dict() for t in runtime.search_tasks(limit=limit)]

    # 取消（切片3）
    async def handle_cancel(params):
        task_id = params.get("task_id", "")
        if not task_id:
            raise ValueError("task_id 不能为空")
        cancelled = await runtime.cancel_task(task_id)
        if not cancelled:
            raise ValueError(f"任务不存在或未在运行: {task_id}")
        return {"cancelled": True, "task_id": task_id}

    server.register("ping", handle_ping)
    server.register("daemon.shutdown", handle_shutdown)
    server.register("task.submit", handle_submit)
    server.register("task.status", handle_status)
    server.register("task.list", handle_list)
    server.register("task.cancel", handle_cancel)