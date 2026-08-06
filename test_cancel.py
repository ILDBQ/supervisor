"""测试取消任务功能"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import asyncio
from core.supervisor import Supervisor
from core.task import TaskStatus
from adapters.registry import AdapterRegistry
from config.settings import Settings
from core.security import SecurityGate
from core.repository import TaskRepository


async def test_cancel():
    # 使用内存数据库，不影响持久化数据
    import tempfile
    tmp_db = os.path.join(tempfile.gettempdir(), "test_cancel_tasks.db")
    if os.path.exists(tmp_db):
        os.remove(tmp_db)
    repo = TaskRepository(tmp_db)

    settings = Settings.get_instance()
    registry = AdapterRegistry()
    registry.load_defaults()
    gate = SecurityGate()
    sup = Supervisor(registry=registry, settings=settings, security_gate=gate, repository=repo)

    # 1. 创建任务
    task = sup.create_task("写一个 Python 脚本")
    print(f"[OK] 创建任务: {task.id}")

    # 2. 检查状态
    assert task.status == TaskStatus.PENDING
    print(f"[OK] 初始状态: {task.status.value}")

    # 3. 模拟取消 — 任务还在 PENDING 状态，应该无法取消
    result = await sup.cancel_task(task.id)
    assert result == False, "PENDING 状态应该无法取消"
    print(f"[OK] PENDING 状态取消返回 False")

    # 4. 手动设置状态为 RUNNING 再取消
    task.transition(TaskStatus.ASSIGNED)
    task.transition(TaskStatus.RUNNING)
    assert task.status == TaskStatus.RUNNING

    result = await sup.cancel_task(task.id)
    print(f"[OK] 取消结果: {result}")
    assert result == True
    assert task.status == TaskStatus.CANCELLED
    print(f"[OK] 取消后状态: {task.status.value}")

    # 5. 验证持久化
    loaded = repo.load_task(task.id)
    assert loaded is not None
    assert loaded.status == TaskStatus.CANCELLED
    print(f"[OK] 持久化验证: 状态={loaded.status.value}")

    # 6. 测试 already cancelled 的任务
    result = await sup.cancel_task(task.id)
    assert result == False
    print(f"[OK] 已取消任务再次取消返回 False")

    # 7. 测试 REVIEWING 状态的取消
    task2 = sup.create_task("另一个任务")
    task2.transition(TaskStatus.ASSIGNED)
    task2.transition(TaskStatus.RUNNING)
    task2.transition(TaskStatus.REVIEWING)
    result = await sup.cancel_task(task2.id)
    assert result == True
    assert task2.status == TaskStatus.CANCELLED
    print(f"[OK] REVIEWING 状态取消成功")

    # 8. 测试 AWAITING_USER 状态的取消
    task3 = sup.create_task("审批中的任务")
    task3.transition(TaskStatus.ASSIGNED)
    task3.transition(TaskStatus.RUNNING)
    task3.transition(TaskStatus.REVIEWING)
    task3.transition(TaskStatus.AWAITING_USER)
    result = await sup.cancel_task(task3.id)
    assert result == True
    assert task3.status == TaskStatus.CANCELLED
    print(f"[OK] AWAITING_USER 状态取消成功")

    # 清理
    repo._local.conn.close()
    for attempt in range(3):
        try:
            os.remove(tmp_db)
            break
        except PermissionError:
            await asyncio.sleep(0.5)
    print()
    print("=" * 40)
    print("  [全部通过] 取消任务功能测试完成")
    print("=" * 40)


if __name__ == "__main__":
    asyncio.run(test_cancel())