"""测试通知系统"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import asyncio
from core.task import Task, TaskStatus
from utils.notifications import (
    Notification, NotificationEvent,
    ConsoleNotifier, create_default_notifier,
)


async def test_notifications():
    notifier = create_default_notifier()

    # 测试各种通知事件
    events = [
        (NotificationEvent.TASK_STARTED, "写一个端口扫描器"),
        (NotificationEvent.TASK_COMPLETED, "写一个端口扫描器"),
        (NotificationEvent.TASK_FAILED, "部署脚本", "连接超时"),
        (NotificationEvent.TASK_AWAITING_APPROVAL, "sudo rm -rf /"),
        (NotificationEvent.TASK_CANCELLED, "正在运行的任务"),
    ]

    for event, prompt, *error in events:
        task = Task(prompt=prompt)
        if error:
            task.error = error[0]
        notif = Notification.from_task(event, task)
        await notifier.send(notif)
        await asyncio.sleep(0.5)

    print()
    print("=" * 40)
    print("  [OK] 通知系统测试完成")
    print("=" * 40)


if __name__ == "__main__":
    asyncio.run(test_notifications())