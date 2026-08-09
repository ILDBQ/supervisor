"""IPC 客户端 — CLI 用，连接 daemon 并发请求

用法:
    client = await IPCClient.connect(host, port, token)
    result = await client.call("ping")
"""

from __future__ import annotations

import asyncio
from typing import Any

from control.protocol import recv_message, send_message, make_request


class IPCError(Exception):
    """IPC 调用错误"""
    pass


class IPCClient:
    """Control Plane IPC 客户端"""

    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        token: str,
    ):
        self._reader = reader
        self._writer = writer
        self._token = token
        self._connected = True

    @classmethod
    async def connect(
        cls, host: str, port: int, token: str, timeout: float = 5
    ) -> "IPCClient":
        """连接并认证"""
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=timeout
            )
        except (OSError, asyncio.TimeoutError) as e:
            raise IPCError(f"连接 daemon 失败: {e}")

        client = cls(reader, writer, token)
        # 认证
        resp = await client.call("auth", {"token": token})
        if not resp:
            raise IPCError("认证失败")
        return client

    async def call(self, method: str, params: dict | None = None) -> Any:
        """发送请求并等待响应，返回 result 字段"""
        req = make_request(method, params)
        await send_message(self._writer, req)
        resp = await recv_message(self._reader)
        if resp is None:
            self._connected = False
            raise IPCError(f"连接已关闭 (method={method})")
        if not resp.get("ok"):
            raise IPCError(f"daemon 返回错误: {resp.get('error', 'unknown')}")
        return resp.get("result")

    async def close(self) -> None:
        self._connected = False
        try:
            self._writer.close()
            await self._writer.wait_closed()
        except Exception:
            pass