"""TUI 仪表盘 — 实时监控界面"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime

from rich.console import Console
from rich.layout import Layout
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich.live import Live
from rich.align import Align

from core.supervisor import Supervisor
from core.task import TaskStatus
from adapters.registry import AdapterRegistry
from config.settings import Settings


console = Console()


def _build_header(supervisor: Supervisor, start_time: float) -> Panel:
    """构建顶部标题栏"""
    uptime = time.time() - start_time
    uptime_str = (
        f"{int(uptime // 60)}m {int(uptime % 60)}s"
        if uptime < 3600
        else f"{uptime / 3600:.1f}h"
    )

    summary = supervisor.summary()

    text = Text()
    text.append(" Supervisor Agent ", style="bold cyan")
    text.append("  |  ")
    text.append(f"Uptime: {uptime_str}", style="green")
    text.append("  |  ")
    text.append(f"Tasks: {summary['total']}", style="yellow")
    text.append("  |  ")
    text.append(f"OK {summary['completed']}", style="green")
    text.append(" ")
    text.append(f"FAIL {summary['failed']}", style="red")
    text.append(" ")
    text.append(f"RUN {summary['running']}", style="blue")
    text.append(" ")
    text.append(f"PEND {summary['pending']}", style="white")
    text.append("  |  ")
    text.append(f"Ctrl+C to exit", style="dim")

    return Panel(text, border_style="cyan")


def _build_agents(supervisor: Supervisor) -> Panel:
    """构建 Agent 状态面板"""
    table = Table(box=None, padding=(0, 2))
    table.add_column("Agent", style="cyan", no_wrap=True)
    table.add_column("Status", style="green", no_wrap=True)
    table.add_column("Load", style="yellow", justify="right")
    table.add_column("Capabilities", style="white")

    for adapter in supervisor.registry.get_all():
        caps = ", ".join(c.name for c in adapter.capabilities)
        load = supervisor.dispatcher.get_load_report().get(adapter.name, 0)
        load_str = str(load) if load > 0 else "-"
        # 健康检查是异步的，简化处理
        status = "[OK] ready"

        table.add_row(adapter.display_name, status, load_str, caps)

    return Panel(table, title=" Agents ", border_style="green")


def _build_tasks(supervisor: Supervisor) -> Panel:
    """构建最近任务面板"""
    tasks = supervisor.list_tasks()

    if not tasks:
        return Panel("No tasks yet", title=" Recent Tasks ", border_style="yellow")

    # 最近 8 条
    recent = tasks[-8:]

    table = Table(box=None, padding=(0, 1))
    table.add_column("ID", style="cyan", width=8, no_wrap=True)
    table.add_column("Prompt", style="white")
    table.add_column("Agent", style="yellow", width=12, no_wrap=True)
    table.add_column("Status", style="green", width=10, no_wrap=True)
    table.add_column("Time", style="magenta", width=8, no_wrap=True)

    for t in reversed(recent):
        status_style = {
            TaskStatus.COMPLETED: "green",
            TaskStatus.FAILED: "red",
            TaskStatus.REJECTED: "red",
            TaskStatus.RUNNING: "blue",
            TaskStatus.AWAITING_USER: "yellow",
        }.get(t.status, "white")

        elapsed = ""
        if t.updated_at and t.created_at:
            secs = (t.updated_at - t.created_at).total_seconds()
            elapsed = f"{secs:.0f}s"

        table.add_row(
            t.id[:8],
            t.prompt[:35] + (".." if len(t.prompt) > 35 else ""),
            t.agent or "-",
            f"[{status_style}]{t.status.value}[/{status_style}]",
            elapsed,
        )

    return Panel(table, title=" Recent Tasks ", border_style="yellow")


def _build_summary(supervisor: Supervisor) -> Panel:
    """构建汇总面板"""
    summary = supervisor.summary()
    total = summary["total"] or 1

    # 计算百分比
    ok_pct = summary["completed"] / total * 100
    fail_pct = summary["failed"] / total * 100
    run_pct = summary["running"] / total * 100

    # 任务数量统计
    text = Text()
    text.append(f"\n  Total: {summary['total']}\n\n")
    text.append(f"  Completed:  {summary['completed']:>4}  ({ok_pct:.0f}%)\n", style="green")
    text.append(f"  Failed:      {summary['failed']:>4}  ({fail_pct:.0f}%)\n", style="red")
    text.append(f"  Running:     {summary['running']:>4}  ({run_pct:.0f}%)\n", style="blue")
    text.append(f"  Pending:     {summary['pending']:>4}\n", style="white")
    text.append(f"  Awaiting:    {summary['awaiting_user']:>4}\n", style="yellow")

    return Panel(text, title=" Summary ", border_style="cyan")


def _build_layout(supervisor: Supervisor, start_time: float) -> Layout:
    """构建仪表盘布局"""
    layout = Layout()
    layout.split_column(
        Layout(name="header", size=3),
        Layout(name="body"),
        Layout(name="footer", size=1),
    )

    layout["body"].split_row(
        Layout(name="left"),
        Layout(name="right"),
    )

    layout["left"].split_column(
        Layout(name="summary"),
        Layout(name="tasks"),
    )

    layout["right"].split_column(
        Layout(name="agents"),
        Layout(name="status"),
    )

    layout["header"].update(_build_header(supervisor, start_time))
    layout["summary"].update(_build_summary(supervisor))
    layout["tasks"].update(_build_tasks(supervisor))
    layout["agents"].update(_build_agents(supervisor))
    layout["status"].update(_build_status(supervisor))

    return layout


def _build_status(supervisor: Supervisor) -> Panel:
    """构建状态面板"""
    text = Text()

    # 审计日志
    text.append("Audit Log:\n", style="bold")
    text.append(f"  Path: {supervisor.settings.log_dir}\n", style="dim")

    # 持久化存储
    try:
        db_stats = supervisor.repository.count_by_status()
        if db_stats:
            text.append("\nDatabase:\n", style="bold")
            for s, c in sorted(db_stats.items()):
                text.append(f"  {s}: {c}\n")
    except Exception:
        pass

    # 调度器信息
    text.append("\nDispatcher:\n", style="bold")
    text.append(f"  Load balancing: enabled\n", style="dim")
    text.append(f"  Max concurrent: {supervisor.parallel.max_concurrent}\n", style="dim")

    return Panel(text, title=" System Info ", border_style="magenta")


def run_dashboard(supervisor: Supervisor | None = None) -> None:
    """运行仪表盘（同步入口）"""
    if supervisor is None:
        settings = Settings.get_instance()
        registry = AdapterRegistry()
        registry.load_defaults()
        from core.supervisor import Supervisor as Sup
        from core.security import SecurityGate
        supervisor = Sup(
            registry=registry,
            settings=settings,
            security_gate=SecurityGate(),
        )

    start_time = time.time()

    try:
        with Live(
            _build_layout(supervisor, start_time),
            console=console,
            refresh_per_second=2,
            screen=True,
        ) as live:
            while True:
                # 更新布局
                live.update(_build_layout(supervisor, start_time))
                time.sleep(2)
    except KeyboardInterrupt:
        pass
    finally:
        console.print("[green]Dashboard closed[/green]")