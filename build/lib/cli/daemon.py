"""v2 daemon 命令 — 常驻控制平面生命周期"""

from __future__ import annotations

import asyncio
import click
from rich.console import Console
from rich.panel import Panel

console = Console()


@click.group()
def daemon():
    """Control Plane 常驻进程管理"""


@daemon.command()
@click.option("--port", default=0, help="监听端口（0=自动）")
@click.option("--foreground", is_flag=True, help="前台运行（不自动后台化）")
def start(port: int, foreground: bool):
    """启动 daemon（单实例）"""
    from control.daemon import DaemonLock

    lock = DaemonLock()
    running = lock.is_running()
    if running:
        console.print(f"[red]daemon 已在运行[/red] (pid={running.pid}, token={running.token[:6]}..., port={running.port})")
        return

    info = lock.acquire(port=port)
    if info is None:
        console.print("[red]获取锁失败，daemon 可能已在运行[/red]")
        return

    console.print(f"[green]daemon 启动[/green] (pid={info.pid}, token={info.token[:6]}...)")

    try:
        # 运行 daemon 事件循环（前台）
        asyncio.run(_run_daemon(lock, info, port))
    except KeyboardInterrupt:
        console.print("\n[yellow]daemon 已停止[/yellow]")
        lock.release()


@daemon.command()
def stop():
    """停止 daemon"""
    from control.daemon import DaemonLock
    from control.client import IPCClient, IPCError

    lock = DaemonLock()
    running = lock.is_running()
    if not running:
        console.print("[yellow]daemon 未在运行[/yellow]")
        return

    try:
        asyncio.run(_call_daemon(running, "daemon.shutdown", {}))
        console.print(f"[green]已请求 daemon 停止[/green] (pid={running.pid})")
    except IPCError as e:
        console.print(f"[red]停止请求失败: {e}[/red]")
        # IPC 失败，尝试直接释放锁（daemon 可能已死）
        if not lock.is_running():
            console.print("[yellow]检测到 daemon 已退出，清理残留锁[/yellow]")


@daemon.command()
def status():
    """查看 daemon 状态"""
    from control.daemon import DaemonLock
    from control.client import IPCClient, IPCError

    lock = DaemonLock()
    running = lock.is_running()
    if not running:
        console.print("[yellow]daemon 未在运行[/yellow]")
        console.print(f"  锁文件: {lock.lock_path}")
        return

    console.print(Panel(
        f"[bold]daemon 运行中[/bold]\n"
        f"  PID: {running.pid}\n"
        f"  Token: {running.token}\n"
        f"  启动: {running.started_at}\n"
        f"  端口: {running.port}\n"
        f"  锁文件: {lock.lock_path}",
        title="Control Plane",
        border_style="cyan",
    ))

    # 探活
    try:
        result = asyncio.run(_call_daemon(running, "ping", {}))
        console.print(f"[green]IPC 正常[/green] (pong: {result})")
    except IPCError as e:
        console.print(f"[yellow]IPC 探活失败: {e}[/yellow]")


@daemon.command()
@click.argument("goal")
@click.option("--timeout", "-t", default=300, help="任务超时秒数")
def submit(goal: str, timeout: int):
    """提交任务到 daemon（后台执行，立即返回 task_id）"""
    from control.daemon import DaemonLock
    from control.client import IPCClient, IPCError

    lock = DaemonLock()
    running = lock.is_running()
    if not running:
        console.print("[red]daemon 未在运行，先执行 `v2 daemon start`[/red]")
        return

    try:
        result = asyncio.run(_call_daemon(
            running, "task.submit", {"goal": goal, "timeout": timeout}
        ))
        console.print(f"[green]已提交:[/green] {result['task_id']}")
        console.print(f"  查询状态: v2 daemon task-status {result['task_id'][:8]}")
    except IPCError as e:
        console.print(f"[red]提交失败: {e}[/red]")


@daemon.command(name="task-status")
@click.argument("task_id")
def task_status(task_id: str):
    """查询 daemon 中任务状态"""
    from control.daemon import DaemonLock
    from control.client import IPCClient, IPCError

    lock = DaemonLock()
    running = lock.is_running()
    if not running:
        console.print("[red]daemon 未在运行[/red]")
        return

    try:
        result = asyncio.run(_call_daemon(
            running, "task.status", {"task_id": task_id}
        ))
        console.print(Panel(
            f"[bold]Task:[/bold] {result['id']}\n"
            f"[bold]Goal:[/bold] {result['goal'][:60]}\n"
            f"[bold]Status:[/bold] {result['status']}\n"
            f"[bold]Created:[/bold] {result['created_at']}",
            title="Task Status",
            border_style="cyan",
        ))
    except IPCError as e:
        console.print(f"[red]查询失败: {e}[/red]")


@daemon.command()
@click.argument("task_id")
def cancel(task_id: str):
    """跨进程取消任务（终止真实进程）"""
    from control.daemon import DaemonLock
    from control.client import IPCClient, IPCError

    lock = DaemonLock()
    running = lock.is_running()
    if not running:
        console.print("[red]daemon 未在运行[/red]")
        return

    try:
        result = asyncio.run(_call_daemon(
            running, "task.cancel", {"task_id": task_id}
        ))
        console.print(f"[green]任务已取消:[/green] {result['task_id']}")
        console.print("[dim]进程已终止，状态已置 CANCELLED[/dim]")
    except IPCError as e:
        console.print(f"[red]取消失败: {e}[/red]")


@daemon.command()
def approvals():
    """列出待审批请求（跨会话）"""
    from control.daemon import DaemonLock
    from control.client import IPCClient, IPCError

    lock = DaemonLock()
    running = lock.is_running()
    if not running:
        console.print("[red]daemon 未在运行[/red]")
        return

    try:
        result = asyncio.run(_call_daemon(running, "approval.list", {}))
        pending = result.get("pending", [])
        if not pending:
            console.print("[yellow]暂无待审批请求[/yellow]")
            return
        from rich.table import Table
        table = Table(title=f"待审批 ({len(pending)} 项)")
        table.add_column("ID", style="cyan")
        table.add_column("Risk", style="yellow")
        table.add_column("Action", style="white")
        table.add_column("Target", style="dim")
        for p in pending:
            table.add_row(p["id"], p["risk_level"], p["action"], p["target"][:50])
        console.print(table)
        console.print("\n使用 `v2 daemon approve <id>` 或 `v2 daemon reject <id>`")
    except IPCError as e:
        console.print(f"[red]查询失败: {e}[/red]")


@daemon.command()
@click.argument("req_id")
def approve(req_id: str):
    """批准审批请求"""
    from control.daemon import DaemonLock
    from control.client import IPCClient, IPCError
    _resolve_approval(req_id, approved=True)


@daemon.command()
@click.argument("req_id")
def reject(req_id: str):
    """拒绝审批请求"""
    from control.daemon import DaemonLock
    from control.client import IPCClient, IPCError
    _resolve_approval(req_id, approved=False)


def _resolve_approval(req_id: str, approved: bool):
    from control.daemon import DaemonLock
    from control.client import IPCClient, IPCError

    lock = DaemonLock()
    running = lock.is_running()
    if not running:
        console.print("[red]daemon 未在运行[/red]")
        return

    try:
        result = asyncio.run(_call_daemon(
            running, "approval.resolve",
            {"req_id": req_id, "approved": approved},
        ))
        action = "已批准" if approved else "已拒绝"
        console.print(f"[green]审批 {action}:[/green] {result['req_id']}")
    except IPCError as e:
        console.print(f"[red]决议失败: {e}[/red]")


# ── 内部 ──────────────────────────────────────────

async def _run_daemon(lock, info, port: int) -> None:
    """daemon 主循环（切片5: + 跨会话异步审批）"""
    from control.server import ControlServer
    from control.handlers import register_runtime_handlers, register_approval_handlers
    from control.handlers import AsyncApprovalHandler
    from core.v2.runtime import V2Runtime
    from core.v2.scheduler import V2Scheduler

    server = ControlServer(token=info.token, port=port)
    runtime = V2Runtime()
    stop_event = asyncio.Event()

    # 异步审批：任务遇危险操作 → 注册请求 → 等待 IPC 决议
    approval_handler = AsyncApprovalHandler()
    runtime.set_approval_handler(approval_handler)

    register_runtime_handlers(server, runtime, stop_event)
    register_approval_handlers(server, approval_handler)

    # 调度器：常驻 tick，submit 走 runtime
    scheduler = V2Scheduler(submit=runtime.submit)

    def handle_schedule_list(params):
        return [{
            "id": s.id, "prompt": s.prompt[:50], "schedule": s.schedule,
            "enabled": s.enabled, "next_run": s.next_run, "run_count": s.run_count,
        } for s in scheduler.list()]

    server.register("schedule.list", handle_schedule_list)

    bound_port = await server.start()
    lock.refresh(port=bound_port)
    console.print(f"[dim]监听 127.0.0.1:{bound_port} (token={info.token[:6]}...)[/dim]")

    # 崩溃恢复 + 常驻调度
    recovered = scheduler.recover()
    if recovered:
        console.print(f"[yellow]崩溃恢复: 重提 {recovered} 个调度 intent[/yellow]")
    await scheduler.start()

    try:
        await stop_event.wait()
    finally:
        # 优雅关闭：取消运行中任务 → 停调度 → 停 server → 释放锁
        try:
            cancelled = await runtime.shutdown()
            if cancelled:
                console.print(f"[yellow]已取消 {cancelled} 个运行中任务[/yellow]")
        except Exception:
            pass
        await scheduler.stop()
        await server.stop()
        lock.release()
        console.print("[green]daemon 已干净退出[/green]")


async def _call_daemon(running, method: str, params: dict):
    """通过 IPC 调用 daemon 方法"""
    from control.client import IPCClient
    client = await IPCClient.connect("127.0.0.1", running.port, running.token)
    try:
        return await client.call(method, params)
    finally:
        await client.close()


def ensure_daemon() -> dict | None:
    """确保 daemon 在运行，返回 (port, token) 连接信息。

    未运行时自动拉起后台 daemon。
    Returns:
        {"port": int, "token": str}；失败返回 None
    """
    from control.daemon import DaemonLock

    lock = DaemonLock()
    running = lock.is_running()
    if running:
        return {"port": running.port, "token": running.token}

    # 自动拉起后台 daemon
    import subprocess, sys
    try:
        creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(
            [sys.executable, "-m", "cli.main", "v2", "daemon", "start"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            creationflags=creationflags if creationflags else 0,
            close_fds=True,
        )
    except Exception as e:
        console.print(f"[red]自动拉起 daemon 失败: {e}[/red]")
        return None

    # 等待 daemon 就绪（锁文件出现且带端口）
    import time
    for _ in range(40):
        time.sleep(0.25)
        running = lock.is_running()
        if running and running.port:
            return {"port": running.port, "token": running.token}
    console.print("[red]等待 daemon 就绪超时[/red]")
    return None


def get_daemon_client():
    """获取已连接并认证的 IPC client；daemon 未运行则拉起"""
    from control.client import IPCClient
    info = ensure_daemon()
    if not info:
        return None
    import asyncio
    return asyncio.run(IPCClient.connect("127.0.0.1", info["port"], info["token"]))


def daemon_submit(goal: str, timeout: int = 300) -> dict | None:
    """经 daemon 提交任务，返回 {task_id}；失败返回 None"""
    import asyncio
    info = ensure_daemon()
    if not info:
        return None
    try:
        return asyncio.run(_call_daemon_from_info(info, "task.submit",
                          {"goal": goal, "timeout": timeout}))
    except Exception as e:
        console.print(f"[red]提交失败: {e}[/red]")
        return None


def daemon_task_status(task_id: str) -> dict | None:
    """经 daemon 查询任务状态；失败返回 None"""
    import asyncio
    info = ensure_daemon()
    if not info:
        return None
    try:
        return asyncio.run(_call_daemon_from_info(info, "task.status",
                          {"task_id": task_id}))
    except Exception as e:
        console.print(f"[red]查询失败: {e}[/red]")
        return None


async def _call_daemon_from_info(info: dict, method: str, params: dict):
    """用 dict 形式连接信息调用 daemon（ensure_daemon 返回的）"""
    from control.client import IPCClient
    client = await IPCClient.connect("127.0.0.1", info["port"], info["token"])
    try:
        return await client.call(method, params)
    finally:
        await client.close()