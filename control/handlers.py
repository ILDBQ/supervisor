"""daemon 处理器注册 — 把 runtime 能力绑定到 IPC server

daemon 和测试共用此函数，保证注册逻辑单一来源。
"""

from __future__ import annotations

import asyncio
import os
from typing import Any


class AsyncApprovalHandler:
    """跨会话异步审批处理器

    daemon 的 runtime 用它：任务遇危险操作 → 注册 pending 请求 → 等待
    用户通过 IPC (approval.resolve) 决议 → 恢复执行。

    用法:
        handler = AsyncApprovalHandler()
        runtime.set_approval_handler(handler)   # 作为 runtime 的审批回调
        pending = handler.list_pending()        # IPC approval.list
        handler.resolve(req_id, True)           # IPC approval.resolve
    """

    def __init__(self):
        self._pending: dict[str, dict] = {}
        self._futures: dict[str, asyncio.Future] = {}

    async def __call__(self, attempt, req, result) -> bool:
        """作为 runtime 审批处理器：注册请求并等待决议"""
        future = asyncio.get_event_loop().create_future()
        self._pending[req.id] = {
            "req": req, "attempt": attempt, "result": result,
        }
        self._futures[req.id] = future
        try:
            # 等待 IPC resolve（approve=True / reject=False）
            approved = await future
            return approved
        finally:
            self._pending.pop(req.id, None)
            self._futures.pop(req.id, None)

    def list_pending(self) -> list[dict]:
        """列出待审批请求"""
        return [
            {
                "id": info["req"].id,
                "action": info["req"].action,
                "target": info["req"].target[:100],
                "risk_level": info["req"].risk_level,
                "context": info["req"].context[:100],
            }
            for info in self._pending.values()
        ]

    def pending_count(self) -> int:
        return len(self._pending)

    def resolve(self, req_id: str, approved: bool) -> bool:
        """决议审批请求。返回 False 表示请求不存在。"""
        future = self._futures.get(req_id)
        if not future:
            return False
        future.set_result(approved)
        return True


def register_approval_handlers(server, approval_handler: AsyncApprovalHandler) -> None:
    """注册跨会话审批 IPC 方法（切片5）"""

    def handle_approval_list(params):
        return {"pending": approval_handler.list_pending()}

    def handle_approval_resolve(params):
        req_id = params.get("req_id", "")
        approved = bool(params.get("approved", False))
        if not approval_handler.resolve(req_id, approved):
            raise ValueError(f"审批请求不存在或已处理: {req_id}")
        return {"resolved": True, "req_id": req_id, "approved": approved}

    server.register("approval.list", handle_approval_list)
    server.register("approval.resolve", handle_approval_resolve)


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