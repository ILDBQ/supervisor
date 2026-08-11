"""远程 Worker — mTLS 加密的 TCP 协议，本地双进程验证

协议：JSON over TLS
  1. Worker 连接 Control Plane（mTLS 双向认证）
  2. Worker 发送 register 消息（id, capabilities, load）
  3. Control Plane 下发 lease/execute 命令
  4. Worker 执行并回传事件
  5. 周期性心跳
"""

from __future__ import annotations

import asyncio
import json
import ssl
import time
import uuid
from dataclasses import dataclass, field
from typing import Any


# ── 消息类型 ─────────────────────────────────────

MSG_REGISTER = "register"
MSG_REGISTER_ACK = "register_ack"
MSG_LEASE = "lease"
MSG_LEASE_ACK = "lease_ack"
MSG_EXECUTE = "execute"
MSG_EXECUTE_RESULT = "execute_result"
MSG_HEARTBEAT = "heartbeat"
MSG_HEARTBEAT_ACK = "heartbeat_ack"
MSG_EVENT = "event"
MSG_CANCEL = "cancel"


@dataclass
class RemoteWorkerResult:
    """远程执行结果"""
    success: bool
    output: str = ""
    error: str = ""
    worker_id: str = ""
    duration: float = 0.0


class WorkerClient:
    """远程 Worker 客户端 — 主动连接 Control Plane"""

    def __init__(self, ssl_context: ssl.SSLContext, worker_id: str = ""):
        self._ssl = ssl_context
        self._worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._connected = False
        self._executor = None  # 由外部注入
        self._pending_results: dict[str, asyncio.Future] = {}

    async def connect(self, host: str, port: int) -> bool:
        """连接 Control Plane"""
        try:
            self._reader, self._writer = await asyncio.open_connection(
                host, port, ssl=self._ssl
            )
            self._connected = True
            await self._send(MSG_REGISTER, {
                "worker_id": self._worker_id,
                "capabilities": ["general", "coding", "debug", "review"],
                "load": 0,
            })
            return True
        except Exception as e:
            return False

    async def _send(self, msg_type: str, data: dict) -> None:
        """发送消息（换行分隔的 JSON）"""
        payload = json.dumps({"type": msg_type, **data}) + "\n"
        self._writer.write(payload.encode("utf-8"))
        await self._writer.drain()

    async def _recv(self) -> dict | None:
        """接收消息"""
        line = await self._reader.readline()
        if not line:
            return None
        try:
            return json.loads(line.decode("utf-8"))
        except Exception:
            return None

    async def heartbeat(self, load: int = 0) -> None:
        """发送心跳"""
        if self._connected:
            await self._send(MSG_HEARTBEAT, {"worker_id": self._worker_id, "load": load})

    def set_executor(self, executor) -> None:
        """注入执行器"""
        self._executor = executor

    async def serve(self, executor=None) -> None:
        """主循环：接收并处理 Control Plane 的命令"""
        if executor:
            self._executor = executor

        while self._connected:
            try:
                msg = await self._recv()
                if msg is None:
                    break

                msg_type = msg.get("type")
                if msg_type == MSG_LEASE:
                    await self._handle_lease(msg)
                elif msg_type == MSG_EXECUTE:
                    await self._handle_execute(msg)
                elif msg_type == MSG_CANCEL:
                    await self._handle_cancel(msg)
                elif msg_type == MSG_HEARTBEAT_ACK:
                    pass  # 心跳确认
            except Exception:
                break

        self._connected = False

    async def _handle_lease(self, msg: dict) -> None:
        """处理租约请求"""
        lease_id = msg.get("lease_id", "")
        await self._send(MSG_LEASE_ACK, {
            "worker_id": self._worker_id,
            "lease_id": lease_id,
            "status": "leased",
        })

    async def _handle_execute(self, msg: dict) -> None:
        """处理执行请求"""
        attempt_id = msg.get("attempt_id", "")
        goal = msg.get("goal", "")
        start = time.time()

        try:
            if self._executor:
                result = await self._executor(goal)
                success = result.success if hasattr(result, 'success') else bool(result)
                output = getattr(result, 'output', str(result))
                error = getattr(result, 'error', "")
            else:
                success = True
                output = f"执行: {goal}"
                error = ""

            await self._send(MSG_EXECUTE_RESULT, {
                "worker_id": self._worker_id,
                "attempt_id": attempt_id,
                "success": success,
                "output": output[:500],
                "error": error[:200],
                "duration": round(time.time() - start, 2),
            })
        except Exception as e:
            await self._send(MSG_EXECUTE_RESULT, {
                "worker_id": self._worker_id,
                "attempt_id": attempt_id,
                "success": False,
                "error": str(e)[:200],
                "duration": round(time.time() - start, 2),
            })

    async def _handle_cancel(self, msg: dict) -> None:
        """处理取消请求"""
        await self._send("cancel_ack", {
            "worker_id": self._worker_id,
            "attempt_id": msg.get("attempt_id", ""),
            "cancelled": True,
        })

    async def close(self) -> None:
        """关闭连接"""
        self._connected = False
        if self._writer:
            self._writer.close()
            try:
                await self._writer.wait_closed()
            except Exception:
                pass


class ControlPlaneServer:
    """Control Plane — 接受 Worker 连接，下发命令"""

    def __init__(self, ssl_context: ssl.SSLContext, host: str = "127.0.0.1", port: int = 0):
        self._ssl = ssl_context
        self._host = host
        self._port = port
        self._server: asyncio.Server | None = None
        self._clients: dict[str, asyncio.StreamWriter] = {}
        self._worker_info: dict[str, dict] = {}
        self._result_queue: asyncio.Queue = asyncio.Queue()

    @property
    def port(self) -> int:
        return self._port

    async def start(self) -> None:
        """启动服务"""
        self._server = await asyncio.start_server(
            self._handle_connection, self._host, self._port, ssl=self._ssl
        )
        self._port = self._server.sockets[0].getsockname()[1]

    async def _handle_connection(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """处理单个 Worker 连接"""
        peer = writer.get_extra_info("peercert")
        if not peer:
            # mTLS 强制：客户端必须提供有效证书
            writer.write(json.dumps({
                "type": "rejected", "reason": "missing_client_cert"
            }).encode("utf-8") + b"\n")
            await writer.drain()
            writer.close()
            return

        # 注册
        line = await reader.readline()
        if not line:
            writer.close()
            return
        msg = json.loads(line.decode("utf-8"))
        if msg.get("type") != MSG_REGISTER:
            writer.close()
            return

        worker_id = msg.get("worker_id", "")
        self._clients[worker_id] = writer
        self._worker_info[worker_id] = {
            "capabilities": msg.get("capabilities", []),
            "load": msg.get("load", 0),
            "peer": peer,
        }

        # 确认注册
        writer.write(json.dumps({
            "type": MSG_REGISTER_ACK, "worker_id": worker_id, "status": "ok"
        }).encode("utf-8") + b"\n")
        await writer.drain()

        # 读取循环
        try:
            while True:
                line = await reader.readline()
                if not line:
                    break
                msg = json.loads(line.decode("utf-8"))
                msg_type = msg.get("type")
                if msg_type == MSG_HEARTBEAT:
                    if worker_id in self._worker_info:
                        self._worker_info[worker_id]["load"] = msg.get("load", 0)
                    writer.write(json.dumps({
                        "type": MSG_HEARTBEAT_ACK, "worker_id": worker_id
                    }).encode("utf-8") + b"\n")
                    await writer.drain()
                elif msg_type in (MSG_LEASE_ACK, MSG_EXECUTE_RESULT, "cancel_ack"):
                    await self._result_queue.put(msg)
        except Exception:
            pass
        finally:
            writer.close()
            self._clients.pop(worker_id, None)

    async def send_lease(self, worker_id: str, step_id: str) -> bool:
        """下发租约"""
        writer = self._clients.get(worker_id)
        if not writer:
            return False
        writer.write(json.dumps({
            "type": MSG_LEASE, "lease_id": f"lease-{uuid.uuid4().hex[:8]}",
            "step_id": step_id,
        }).encode("utf-8") + b"\n")
        await writer.drain()
        return True

    async def send_execute(self, worker_id: str, attempt_id: str, goal: str) -> bool:
        """下发执行命令"""
        writer = self._clients.get(worker_id)
        if not writer:
            return False
        writer.write(json.dumps({
            "type": MSG_EXECUTE, "attempt_id": attempt_id, "goal": goal
        }).encode("utf-8") + b"\n")
        await writer.drain()
        return True

    async def send_cancel(self, worker_id: str, attempt_id: str) -> bool:
        """下发取消命令"""
        writer = self._clients.get(worker_id)
        if not writer:
            return False
        writer.write(json.dumps({
            "type": MSG_CANCEL, "attempt_id": attempt_id
        }).encode("utf-8") + b"\n")
        await writer.drain()
        return True

    def connected_workers(self) -> list[str]:
        return list(self._clients.keys())

    def worker_info(self, worker_id: str) -> dict | None:
        return self._worker_info.get(worker_id)

    async def wait_result(self, timeout: float = 30) -> dict | None:
        """等待一个结果"""
        try:
            return await asyncio.wait_for(self._result_queue.get(), timeout)
        except asyncio.TimeoutError:
            return None

    async def stop(self) -> None:
        """停止服务"""
        if self._server:
            self._server.close()
            await self._server.wait_closed()
        for writer in self._clients.values():
            writer.close()