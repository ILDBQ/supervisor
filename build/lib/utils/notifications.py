"""通知系统 — 桌面通知、Webhook、终端提醒"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any

from core.task import Task, TaskStatus


class NotificationEvent(str, Enum):
    """通知事件类型"""
    TASK_COMPLETED = "task.completed"
    TASK_FAILED = "task.failed"
    TASK_AWAITING_APPROVAL = "task.awaiting_approval"
    TASK_CANCELLED = "task.cancelled"
    TASK_STARTED = "task.started"
    SYSTEM_ERROR = "system.error"


@dataclass
class Notification:
    """通知消息"""
    event: NotificationEvent
    title: str
    message: str
    task_id: str = ""
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_task(cls, event: NotificationEvent, task: Task) -> "Notification":
        messages = {
            NotificationEvent.TASK_COMPLETED: ("任务完成", f"[OK] {task.prompt[:50]}"),
            NotificationEvent.TASK_FAILED: ("任务失败", f"[X] {task.prompt[:50]} — {task.error or '未知错误'}"),
            NotificationEvent.TASK_AWAITING_APPROVAL: ("需要审批", f"[?] {task.prompt[:50]} — 请确认是否放行"),
            NotificationEvent.TASK_CANCELLED: ("任务已取消", f"[-] {task.prompt[:50]}"),
            NotificationEvent.TASK_STARTED: ("任务开始", f"[~] {task.prompt[:50]}"),
        }
        title, msg = messages.get(event, ("通知", task.prompt[:80]))
        return cls(
            event=event,
            title=title,
            message=msg,
            task_id=task.id,
            metadata={"agent": task.agent or "", "status": task.status.value},
        )


class BaseNotifier(ABC):
    """通知器基类"""

    @abstractmethod
    async def send(self, notification: Notification) -> bool:
        """发送通知，返回是否成功"""
        ...


class ConsoleNotifier(BaseNotifier):
    """终端通知 — 打印 + 响铃"""

    def __init__(self, beep: bool = True, verbose: bool = True):
        self.beep = beep
        self.verbose = verbose

    async def send(self, notification: Notification) -> bool:
        if self.verbose:
            icon = {
                NotificationEvent.TASK_COMPLETED: "✅",
                NotificationEvent.TASK_FAILED: "❌",
                NotificationEvent.TASK_AWAITING_APPROVAL: "🤔",
                NotificationEvent.TASK_CANCELLED: "🚫",
                NotificationEvent.TASK_STARTED: "▶️",
            }.get(notification.event, "📢")
            print(f"\n{icon} [{notification.event.value}] {notification.title}")
            print(f"   {notification.message}")
            if notification.task_id:
                print(f"   ID: {notification.task_id[:8]}")

        if self.beep and notification.event in (
            NotificationEvent.TASK_FAILED,
            NotificationEvent.TASK_AWAITING_APPROVAL,
        ):
            print("\a", end="", flush=True)  # 终端响铃

        return True


class WindowsNotifier(BaseNotifier):
    """Windows 桌面通知 — 使用 winotify"""

    def __init__(self, app_name: str = "Supervisor Agent"):
        self.app_name = app_name
        self._enabled = self._check_available()

    @staticmethod
    def _check_available() -> bool:
        try:
            import winotify
            return True
        except ImportError:
            return False

    async def send(self, notification: Notification) -> bool:
        if not self._enabled:
            return False

        try:
            from winotify import Notification as WinNotification

            icon_emoji = {
                NotificationEvent.TASK_COMPLETED: "✅",
                NotificationEvent.TASK_FAILED: "❌",
                NotificationEvent.TASK_AWAITING_APPROVAL: "🤔",
                NotificationEvent.TASK_CANCELLED: "🚫",
            }.get(notification.event, "📢")

            toast = WinNotification(
                app_id=self.app_name,
                title=f"{icon_emoji} {notification.title}",
                msg=notification.message[:200],
                duration="short",
            )

            if notification.task_id:
                toast.add_actions(
                    label="查看详情",
                    launch=f"python -m cli.main show {notification.task_id}",
                )

            toast.show()
            return True
        except Exception as e:
            logging.warning(f"Windows通知失败: {e}")
            return False


class WebhookNotifier(BaseNotifier):
    """Webhook 通知 — POST JSON 到指定 URL"""

    def __init__(self, url: str = "", secret: str = ""):
        self.url = url
        self.secret = secret

    async def send(self, notification: Notification) -> bool:
        if not self.url:
            return False

        try:
            import httpx

            headers = {"Content-Type": "application/json"}
            if self.secret:
                headers["X-Webhook-Secret"] = self.secret

            payload = {
                "event": notification.event.value,
                "title": notification.title,
                "message": notification.message,
                "task_id": notification.task_id,
                "timestamp": notification.timestamp,
                "metadata": notification.metadata,
            }

            async with httpx.AsyncClient(timeout=10) as client:
                r = await client.post(self.url, json=payload, headers=headers)
                return r.status_code < 500
        except Exception as e:
            logging.warning(f"Webhook通知失败: {e}")
            return False


class CompositeNotifier(BaseNotifier):
    """复合通知器 — 同时发送到多个通道"""

    def __init__(self, notifiers: list[BaseNotifier] | None = None):
        self.notifiers = notifiers or []

    def add(self, notifier: BaseNotifier) -> None:
        self.notifiers.append(notifier)

    async def send(self, notification: Notification) -> bool:
        results = await asyncio.gather(
            *[n.send(notification) for n in self.notifiers],
            return_exceptions=True,
        )
        return any(r is True for r in results)


def create_default_notifier() -> CompositeNotifier:
    """创建默认通知器（终端 + Windows 桌面通知）"""
    notifier = CompositeNotifier()
    notifier.add(ConsoleNotifier())
    notifier.add(WindowsNotifier())
    return notifier