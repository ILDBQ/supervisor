"""IPC 服务器 — asyncio TCP，token 认证 + 方法分发

切片1 范围：auth + ping。
后续切片扩展 task.submit/status/cancel、approval 等。
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Callable

from control.protocol import recv_message, send_message, make_response
from control.daemon import DaemonLock


class ControlServer:
    """Control Plane IPC 服务器"""

    def __init__(
        self,
        token: str,
        host: str = "127.0.0.1",
        port: int = 0,
    ):
        self._token = token
        self._host = host
        self._port = port
        self._server: asyncio.Server | None = None
        self._handlers: dict[str, Callable] = {}
        self._authenticated = set()  # writer id → 是否已认证

    @property
    def port(self) -> int:
        return self._port

    # ── 方法注册 ──────────────────────────────────

    def register(self, method: str, handler: Callable) -> None:
        """注册方法处理器（handler(params) -> result 或抛异常）"""
        self._handlers[method] = handler

    # ── 启动 ──────────────────────────────────────

    async def start(self) -> int:
        """启动服务器，返回实际绑定端口"""
        self._server = await asyncio.start_server(
            self._handle_connection, self._host, self._port
        )
        self._port = self._server.sockets[0].getsockname()[1]
        return self._port

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    # ── 连接处理 ──────────────────────────────────

    async def _handle_connection(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        writer_id = id(writer)
        try:
            # 首条必须是 auth
            msg = await recv_message(reader)
            if not msg or msg.get("method") != "auth":
                await send_message(writer, make_response(
                    msg.get("id", "?"), False, error="必须先认证 (auth)"
                ))
                writer.close()
                return
            params = msg.get("params", {})
            if params.get("token") != self._token:
                await send_message(writer, make_response(
                    msg.get("id", "?"), False, error="token 无效"
                ))
                writer.close()
                return
            await send_message(writer, make_response(
                msg.get("id", "?"), True, {"authenticated": True}
            ))
            self._authenticated.add(writer_id)

            # 处理后续请求
            while True:
                req = await recv_message(reader)
                if req is None:
                    break
                method = req.get("method", "")
                handler = self._handlers.get(method)
                if not handler:
                    await send_message(writer, make_response(
                        req.get("id", "?"), False, error=f"未知方法: {method}"
                    ))
                    continue
                try:
                    result = handler(req.get("params", {}))
                    if asyncio.iscoroutine(result):
                        result = await result
                    await send_message(writer, make_response(
                        req.get("id", "?"), True, result=result
                    ))
                except Exception as e:
                    logging.warning(f"方法 {method} 执行失败: {e}")
                    await send_message(writer, make_response(
                        req.get("id", "?"), False, error=str(e)
                    ))
        except Exception as e:
            logging.debug(f"连接异常: {e}")
        finally:
            self._authenticated.discard(writer_id)
            try:
                writer.close()
            except Exception:
                pass