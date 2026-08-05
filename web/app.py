"""Web UI — FastAPI 实时仪表盘"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader

from core.supervisor import Supervisor
from core.task import TaskStatus
from core.security import SecurityGate
from adapters.registry import AdapterRegistry
from config.settings import Settings

# ── Supervisor 单例 ───────────────────────────────

_supervisor: Supervisor | None = None


def get_supervisor() -> Supervisor:
    global _supervisor
    if _supervisor is None:
        settings = Settings.get_instance()
        registry = AdapterRegistry()
        registry.load_defaults()
        from core.security import SecurityGate
        _supervisor = Supervisor(
            registry=registry,
            settings=settings,
            security_gate=SecurityGate(),
        )
    return _supervisor


# ── FastAPI ───────────────────────────────────────

app = FastAPI(title="Supervisor Agent Web UI")

_template_dir = Path(__file__).parent / "templates"
_jinja_env = Environment(
    loader=FileSystemLoader(str(_template_dir)),
    autoescape=True,
)


def _render(template_name: str, **context) -> str:
    """渲染 Jinja2 模板"""
    template = _jinja_env.get_template(template_name)
    return template.render(**context)


# ── Pages ─────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request):
    sup = get_supervisor()
    summary = sup.summary()
    tasks = sup.list_tasks()[-20:]
    agents = [
        {
            "name": a.name,
            "display_name": a.display_name,
            "capabilities": [c.name for c in a.capabilities],
            "load": sup.dispatcher.get_load_report().get(a.name, 0),
        }
        for a in sup.registry.get_all()
    ]
    return HTMLResponse(_render("index.html",
        summary=summary,
        tasks=list(reversed(tasks)),
        agents=agents,
    ))


@app.get("/tasks", response_class=HTMLResponse)
async def task_list(request: Request, status: str | None = None, q: str | None = None):
    sup = get_supervisor()

    if q:
        tasks = sup.repository.search(q)
    elif status:
        try:
            s = TaskStatus(status)
            tasks = sup.repository.load_by_status(s)
        except ValueError:
            tasks = sup.repository.load_recent(100)
    else:
        tasks = sup.repository.load_recent(100)

    all_statuses = [s.value for s in TaskStatus]
    return HTMLResponse(_render("tasks.html",
        tasks=tasks,
        current_status=status,
        query=q,
        all_statuses=all_statuses,
    ))


@app.get("/tasks/{task_id}", response_class=HTMLResponse)
async def task_detail(request: Request, task_id: str):
    sup = get_supervisor()
    task = sup.get_task(task_id) or sup.repository.load_task(task_id)
    if not task:
        return HTMLResponse(
            _render("404.html", message=f"任务 {task_id} 不存在"),
            status_code=404,
        )
    return HTMLResponse(_render("task.html", task=task))


# ── API ───────────────────────────────────────────

@app.get("/api/summary")
async def api_summary():
    sup = get_supervisor()
    return sup.summary()


@app.get("/api/tasks")
async def api_tasks(limit: int = 20):
    sup = get_supervisor()
    tasks = sup.repository.load_recent(limit)
    return [
        {
            "id": t.id,
            "prompt": t.prompt[:60],
            "agent": t.agent,
            "status": t.status.value,
            "created_at": t.created_at.isoformat(),
        }
        for t in tasks
    ]


@app.get("/api/agents")
async def api_agents():
    sup = get_supervisor()
    return [
        {
            "name": a.name,
            "display_name": a.display_name,
            "capabilities": [c.name for c in a.capabilities],
            "load": sup.dispatcher.get_load_report().get(a.name, 0),
        }
        for a in sup.registry.get_all()
    ]


@app.post("/api/tasks")
async def api_create_task(request: Request):
    """创建任务"""
    body = await request.json()
    prompt = body.get("prompt", "")
    agent = body.get("agent", "")
    if not prompt:
        return JSONResponse({"success": False, "error": "prompt 不能为空"}, status_code=400)

    sup = get_supervisor()
    task = sup.create_task(prompt)
    task.metadata["force_agent"] = agent if agent else ""
    asyncio.create_task(sup.run_task(task))
    await _broadcast({"type": "task.created", "task_id": task.id})
    return {"success": True, "task_id": task.id}


@app.post("/api/tasks/{task_id}/cancel")
async def api_cancel(task_id: str):
    sup = get_supervisor()
    success = await sup.cancel_task(task_id)
    if success:
        await _broadcast({"type": "task.cancelled", "task_id": task_id})
    return {"success": success}


# ── WebSocket ─────────────────────────────────────

connected_clients: set[WebSocket] = set()


async def _broadcast(data: dict) -> None:
    """向所有 WebSocket 客户端广播消息"""
    dead = set()
    for ws in connected_clients:
        try:
            await ws.send_json(data)
        except Exception:
            dead.add(ws)
    connected_clients -= dead


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    connected_clients.add(websocket)
    try:
        while True:
            data = await websocket.receive_text()
            if data == "ping":
                await websocket.send_json({"type": "pong", "clients": len(connected_clients)})
    except WebSocketDisconnect:
        pass
    finally:
        connected_clients.discard(websocket)


# ── 启动入口 ──────────────────────────────────────

def run(host: str = "127.0.0.1", port: int = 8080):
    import uvicorn
    print(f"🌐 Web UI: http://{host}:{port}")
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    run()