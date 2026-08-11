"""daemon 处理器注册 — 把 runtime 能力绑定到 IPC server

daemon 和测试共用此函数，保证注册逻辑单一来源。
"""

from __future__ import annotations

import asyncio
import os
from typing import Any


class AsyncApprovalHandler:
    """跨会话异步审批处理器（持久化到 SQLite）

    daemon 的 runtime 用它：任务遇危险操作 → 注册 pending 请求（落库）
    → 等待用户通过 IPC (approval.resolve) 决议 → 恢复执行。

    daemon 重启后，pending 请求从 SQLite 恢复可见，用户可继续决议
    （live 任务已随 daemon 丢失，决议只标记状态，需重提执行）。
    """

    def __init__(self, store: Any = None):
        if store is None:
            from control.approval_store import ApprovalStore
            store = ApprovalStore()
        self._store = store
        self._pending: dict[str, dict] = {}
        self._futures: dict[str, asyncio.Future] = {}

    async def __call__(self, attempt, req, result) -> bool:
        """作为 runtime 审批处理器：落库注册请求并等待决议"""
        # 先持久化（daemon 重启后可见）
        self._store.save(
            req_id=req.id,
            attempt_id=getattr(attempt, "id", ""),
            action=req.action,
            target=req.target,
            risk_level=req.risk_level,
            context=req.context,
        )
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
        """列出待审批请求（从持久化存储读取，跨重启可见）"""
        pending = self._store.list_pending()
        # 与内存中的 live 请求合并（内存的是最新的）
        live_ids = {req.id for req in (info["req"] for info in self._pending.values())}
        seen = {p["id"] for p in pending}
        for req in self._pending.values():
            if req["req"].id not in seen:
                pending.append({
                    "id": req["req"].id,
                    "action": req["req"].action,
                    "target": req["req"].target[:100],
                    "risk_level": req["req"].risk_level,
                    "context": req["req"].context[:100],
                })
        return pending

    def pending_count(self) -> int:
        return self._store.pending_count()

    def resolve(self, req_id: str, approved: bool) -> bool:
        """决议审批请求。落库标记 + 若有 live 任务则恢复。

        Returns: True=请求存在已处理；False=请求不存在
        """
        # 持久化标记（无论是否有 live future）
        existing = self._store.get(req_id)
        if existing is None:
            return False
        self._store.mark_resolved(req_id, "approved" if approved else "rejected")

        # 若有 live 任务（future），恢复它
        future = self._futures.get(req_id)
        if future and not future.done():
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