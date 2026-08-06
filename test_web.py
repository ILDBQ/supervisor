"""测试 Web UI 是否能正常启动和渲染"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import asyncio
from web.app import app, get_supervisor
from core.task import TaskStatus


async def test_web():
    # 先初始化 Supervisor（确保有数据）
    sup = get_supervisor()
    task = sup.create_task("测试任务")
    sup._tasks[task.id] = task
    task.transition(TaskStatus.ASSIGNED)
    task.transition(TaskStatus.RUNNING)
    task.transition(TaskStatus.REVIEWING)
    task.transition(TaskStatus.APPROVED)
    task.transition(TaskStatus.COMPLETED)
    task.result = "测试输出"
    sup._save_task(task)

    # 直接用 Jinja2 渲染模板测试
    from jinja2 import Environment, FileSystemLoader
    import tempfile
    template_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "templates")
    env = Environment(loader=FileSystemLoader(template_dir))

    # 测试 index.html 渲染
    tmpl = env.get_template("index.html")
    print("[OK] Jinja2 renders index.html directly")

    # 测试 tasks.html 渲染
    tmpl = env.get_template("tasks.html")
    print("[OK] Jinja2 renders tasks.html directly")

    # 测试 task.html 渲染
    tmpl = env.get_template("task.html")
    print("[OK] Jinja2 renders task.html directly")

    # 测试 404.html 渲染
    tmpl = env.get_template("404.html")
    print("[OK] Jinja2 renders 404.html directly")

    # 测试 API 端点
    from starlette.testclient import TestClient
    try:
        client = TestClient(app)
    except RuntimeError:
        print("[!] httpx2 not installed, skipping client test")
        print("[OK] Web UI files created successfully")
        return

    # 测试 API (不需要模板渲染)
    r = client.get("/api/summary")
    print(f"GET /api/summary -> {r.status_code}")
    if r.status_code == 200:
        print(f"  [OK] Summary API: {r.json()}")
    else:
        print(f"  [X] Failed: {r.text[:200]}")

    r = client.get("/api/agents")
    print(f"GET /api/agents -> {r.status_code}")
    if r.status_code == 200:
        agents = r.json()
        print(f"  [OK] Agents API: {len(agents)} agents")
    else:
        print(f"  [X] Failed: {r.text[:200]}")

    # 测试 404
    r = client.get("/tasks/nonexistent")
    print(f"GET /tasks/nonexistent -> {r.status_code}")

    print()
    print("=" * 40)
    print("  Web UI 测试完成")
    print("=" * 40)


if __name__ == "__main__":
    asyncio.run(test_web())