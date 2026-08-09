"""IPC 消息协议 — JSON over newline-delimited

请求:  {"id": "...", "method": "...", "params": {...}}
响应:  {"id": "...", "ok": true, "result": {...}}  |  {"id":"...","ok":false,"error":"..."}
事件:  {"type": "...", "data": {...}}
"""

from __future__ import annotations

import asyncio
import json
from typing import Any


class ProtocolError(Exception):
    """协议错误"""
    pass


async def send_message(writer: asyncio.StreamWriter, msg: dict) -> None:
    """发送一条消息（换行分隔的 JSON）"""
    writer.write(json.dumps(msg, ensure_ascii=False).encode("utf-8") + b"\n")
    await writer.drain()


async def recv_message(reader: asyncio.StreamReader, timeout: float = 30) -> dict | None:
    """接收一条消息。连接关闭返回 None。"""
    try:
        line = await asyncio.wait_for(reader.readline(), timeout=timeout)
    except asyncio.TimeoutError:
        raise ProtocolError("读取超时")
    if not line:
        return None
    try:
        return json.loads(line.decode("utf-8"))
    except json.JSONDecodeError as e:
        raise ProtocolError(f"JSON 解析失败: {e}")


def make_request(method: str, params: dict | None = None, req_id: str | None = None) -> dict:
    """构造请求"""
    import uuid
    return {
        "id": req_id or uuid.uuid4().hex[:12],
        "method": method,
        "params": params or {},
    }


def make_response(req_id: str, ok: bool, result: Any = None, error: str = "") -> dict:
    """构造响应"""
    return {"id": req_id, "ok": ok, "result": result, "error": error}