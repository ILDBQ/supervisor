"""v2 Web UI — 实时监控 v2 任务状态"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse
from jinja2 import Environment, FileSystemLoader

from core.v2.runtime import V2Runtime
from core.v2.state_machine import TaskStatus

app = FastAPI(title="Supervisor v2 Monitor")

_template_dir = Path(__file__).parent / "templates"
_jinja_env = Environment(
    loader=FileSystemLoader(str(_template_dir)),
    autoescape=True,
)


def _render(template_name: str, **context) -> str:
    template = _jinja_env.get_template(template_name)
    return template.render(**context)


def _get_runtime() -> V2Runtime:
    return V2Runtime()


# ── Pages ─────────────────────────────────────────

@app.get("/v2", response_class=HTMLResponse)
async def dashboard():
    runtime = _get_runtime()
    tasks = runtime.list_tasks()

    # 统计
    total = len(tasks)
    completed = sum(1 for t in tasks if t.status == TaskStatus.ACCEPTED)
    failed = sum(1 for t in tasks if t.status == TaskStatus.FAILED)
    running = sum(1 for t in tasks if t.status in (TaskStatus.RUNNING, TaskStatus.PLANNING))
    pending_review = sum(1 for t in tasks if t.status == TaskStatus.READY_FOR_REVIEW)

    return HTMLResponse(_render("v2_dashboard.html",
        tasks=sorted(tasks, key=lambda t: t.created_at, reverse=True)[:20],
        stats={"total": total, "completed": completed, "failed": failed,
               "running": running, "pending_review": pending_review},
    ))


# ── API ───────────────────────────────────────────

@app.get("/v2/api/tasks")
async def api_tasks():
    runtime = _get_runtime()
    tasks = runtime.list_tasks()
    return [
        {
            "id": t.id[:8],
            "goal": t.goal[:60],
            "status": t.status.value,
            "created_at": t.created_at.isoformat(),
        }
        for t in sorted(tasks, key=lambda t: t.created_at, reverse=True)
    ]


@app.get("/v2/api/stats")
async def api_stats():
    runtime = _get_runtime()
    tasks = runtime.list_tasks()
    total = len(tasks)
    return {
        "total": total,
        "completed": sum(1 for t in tasks if t.status == TaskStatus.ACCEPTED),
        "failed": sum(1 for t in tasks if t.status == TaskStatus.FAILED),
        "running": sum(1 for t in tasks if t.status in (TaskStatus.RUNNING, TaskStatus.PLANNING)),
        "pending_review": sum(1 for t in tasks if t.status == TaskStatus.READY_FOR_REVIEW),
    }


@app.get("/v2/api/tasks/{task_id}")
async def api_task_detail(task_id: str):
    runtime = _get_runtime()
    task = runtime.load_task(task_id)
    if not task:
        return JSONResponse({"error": "not found"}, status_code=404)
    return task.to_dict()


@app.get("/v2/api/events", response_class=JSONResponse)
async def api_recent_events():
    """返回最近的事件日志"""
    runtime = _get_runtime()
    log_file = Path(runtime._logs_dir) / "runtime.log"
    events = []
    if log_file.exists():
        import json
        with open(log_file, "r") as f:
            for line in f:
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return events[-50:]  # 最近 50 条


# ── WebSocket ─────────────────────────────────────

connected_clients: set[WebSocket] = set()


async def broadcast_event(event_type: str, data: dict) -> None:
    """向所有客户端广播事件"""
    import json
    dead = set()
    for ws in connected_clients:
        try:
            await ws.send_json({"type": event_type, "data": data})
        except Exception:
            dead.add(ws)
    connected_clients -= dead


@app.websocket("/v2/ws")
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