"""测试通知系统"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from core.task import Task, TaskStatus
from utils.notifications import (
    Notification, NotificationEvent,
    ConsoleNotifier, CompositeNotifier, create_default_notifier,
)


class TestNotification:
    def test_from_task_completed(self):
        task = Task(prompt="写代码")
        task.transition(TaskStatus.ASSIGNED)
        task.transition(TaskStatus.RUNNING)
        task.transition(TaskStatus.REVIEWING)
        task.transition(TaskStatus.APPROVED)
        task.transition(TaskStatus.COMPLETED)
        notif = Notification.from_task(NotificationEvent.TASK_COMPLETED, task)
        assert notif.event == NotificationEvent.TASK_COMPLETED
        assert "写代码" in notif.message
        assert notif.task_id == task.id

    def test_from_task_failed(self):
        task = Task(prompt="部署")
        task.error = "连接超时"
        notif = Notification.from_task(NotificationEvent.TASK_FAILED, task)
        assert notif.event == NotificationEvent.TASK_FAILED
        assert "连接超时" in notif.message

    def test_from_task_awaiting_approval(self):
        task = Task(prompt="rm -rf /")
        notif = Notification.from_task(NotificationEvent.TASK_AWAITING_APPROVAL, task)
        assert notif.event == NotificationEvent.TASK_AWAITING_APPROVAL
        assert "审批" in notif.title

    def test_from_task_cancelled(self):
        task = Task(prompt="长任务")
        notif = Notification.from_task(NotificationEvent.TASK_CANCELLED, task)
        assert notif.event == NotificationEvent.TASK_CANCELLED

    def test_from_task_started(self):
        task = Task(prompt="开始")
        notif = Notification.from_task(NotificationEvent.TASK_STARTED, task)
        assert notif.event == NotificationEvent.TASK_STARTED

    def test_timestamp(self):
        task = Task(prompt="test")
        notif = Notification.from_task(NotificationEvent.TASK_COMPLETED, task)
        assert notif.timestamp is not None


class TestConsoleNotifier:
    def test_send_returns_true(self):
        notifier = ConsoleNotifier(beep=False, verbose=False)
        task = Task(prompt="test")
        notif = Notification.from_task(NotificationEvent.TASK_COMPLETED, task)
        result = asyncio_run(notifier.send(notif))
        assert result is True


def asyncio_run(coro):
    """同步运行协程"""
    import asyncio
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            import threading
            result = [None]
            e = [None]
            def run():
                try:
                    result[0] = asyncio.run(coro)
                except Exception as ex:
                    e[0] = ex
            t = threading.Thread(target=run)
            t.start()
            t.join()
            if e[0]:
                raise e[0]
            return result[0]
        return loop.run_until_complete(coro)
    except RuntimeError:
        return asyncio.run(coro)