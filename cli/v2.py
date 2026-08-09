"""v2 CLI 命令 — 通过 --v2 标志进入"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import click
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

console = Console()


def _ensure_v2_dir() -> str:
    """确保 v2 数据目录存在"""
    v2_dir = Path(os.path.expanduser("~/.supervisor/v2"))
    for sub in ["workspace", "logs", "data"]:
        (v2_dir / sub).mkdir(parents=True, exist_ok=True)
    return str(v2_dir)


def _get_v2_runtime():
    """获取 v2 Runtime 实例（统一配置 CLI 审批处理器）"""
    from core.v2.runtime import V2Runtime
    rt = V2Runtime()
    rt.set_approval_handler(_cli_approval_handler)
    return rt


def _get_cli_security_enforcer():
    """获取 CLI 安全强制器（统一审批配置，供 DAG 等复用）"""
    from core.v2.security_enforcer import SecurityEnforcer
    return SecurityEnforcer(approval_handler=_cli_approval_handler)


# ── 命令组 ──────────────────────────────────────

@click.group()
def v2():
    """v2 执行路径"""
    pass


# 挂载 daemon 子组（Control Plane 生命周期）
from cli.daemon import daemon as _daemon_group
v2.add_command(_daemon_group)


@v2.command()
@click.argument("goal")
@click.option("--timeout", "-t", default=300, help="超时秒数")
@click.option("--watch", "-w", is_flag=True, help="轮询等待完成")
def run(goal: str, timeout: int, watch: bool):
    """运行一个目标（经 daemon，跨进程可管理/审批/取消）"""
    from cli.daemon import daemon_submit, daemon_task_status

    console.print(Panel(
        f"[bold]目标:[/bold] {goal[:100]}",
        title="v2 Run (daemon)",
        border_style="cyan",
    ))

    result = daemon_submit(goal, timeout)
    if not result:
        console.print("[red]提交失败[/red]")
        return
    task_id = result["task_id"]

    console.print(f"[green]已提交到 daemon:[/green] {task_id[:8]}")
    console.print(f"  查询:   v2 daemon task-status {task_id[:8]}")
    console.print(f"  取消:   v2 daemon cancel {task_id[:8]}")
    console.print(f"  审批:   v2 daemon approvals")

    if not watch:
        console.print("[dim]使用 --watch 等待完成[/dim]")
        return

    # 轮询等待完成
    import time as _time
    status = ""
    while True:
        _time.sleep(1)
        t = daemon_task_status(task_id)
        if not t:
            break
        if t["status"] != status:
            status = t["status"]
            console.print(f"  [{status}] ...")
        if status in ("ready_for_review", "failed", "cancelled"):
            console.print(f"\n[bold]最终状态:[/bold] {status}")
            break

        if status in ("ready_for_review", "failed", "cancelled"):
            console.print(f"\n[bold]最终状态:[/bold] {status}")
            break


@v2.command()
@click.argument("goals", nargs=-1, required=True)
@click.option("--max-parallel", "-P", default=3, help="最大并行数")
@click.option("--timeout", "-t", default=300, help="单任务超时秒数")
def batch(goals: list[str], max_parallel: int, timeout: int):
    """批量并行执行多个目标"""
    runtime = _get_v2_runtime()

    console.print(Panel(
        f"[bold]批量执行 {len(goals)} 个目标[/bold] (并行: {max_parallel})",
        title="v2 Batch",
        border_style="cyan",
    ))

    results = asyncio.run(
        runtime.run_batch(list(goals), max_concurrent=max_parallel, timeout=timeout)
    )

    # 汇总表
    table = Table(title="Batch 结果")
    table.add_column("ID", style="cyan")
    table.add_column("Goal", style="white")
    table.add_column("Status", style="green")
    table.add_column("Duration", style="magenta", justify="right")

    ok = 0
    for r in results:
        status_style = "green" if r.status == "ready_for_review" else "red"
        icon = "[OK]" if r.status == "ready_for_review" else "[X]"
        if r.status == "ready_for_review":
            ok += 1
        table.add_row(
            r.task_id[:8],
            (r.steps[0].get("goal", "?")[:40] if r.steps else "?"),
            f"[{status_style}]{icon} {r.status}[/{status_style}]",
            f"{r.duration:.1f}s",
        )

    console.print(table)
    console.print(
        f"\n[bold]汇总:[/bold] [green]{ok} 成功[/green] / "
        f"[red]{len(results) - ok} 失败[/red] / "
        f"共 {len(results)}"
    )


@v2.command()
def status():
    """查看 v2 系统状态"""
    runtime = _get_v2_runtime()
    tasks = runtime.list_tasks()

    console.print(Panel(
        "[bold]v2 Runtime Status[/bold]",
        border_style="cyan",
    ))

    v2_dir = os.path.expanduser("~/.supervisor/v2")
    console.print(f"  Data dir: {v2_dir}")
    console.print(f"  Tasks: {len(tasks)}")

    if tasks:
        table = Table(title="Recent Tasks")
        table.add_column("ID", style="cyan")
        table.add_column("Goal", style="white")
        table.add_column("Status", style="green")
        for t in tasks[-5:]:
            table.add_row(t.id[:8], t.goal[:40], t.status.value)
        console.print(table)


@v2.command()
@click.argument("task_id")
def show(task_id: str):
    """查看 Task 详情"""
    runtime = _get_v2_runtime()
    task = runtime.load_task(task_id)

    if not task:
        console.print(f"[red]Task {task_id} 不存在[/red]")
        return

    console.print(Panel(
        f"[bold]ID:[/bold] {task.id}\n"
        f"[bold]Goal:[/bold] {task.goal}\n"
        f"[bold]Status:[/bold] {task.status.value}\n"
        f"[bold]Created:[/bold] {task.created_at.isoformat()}",
        title="Task Detail",
        border_style="cyan",
    ))


@v2.command()
@click.option("--limit", "-l", default=50, help="最大条数")
@click.option("--status", "-s", help="按状态筛选 (draft/planning/running/failed/...)")
@click.option("--query", "-q", default="", help="按关键词搜索")
def history(limit: int, status: str | None, query: str):
    """查看历史任务"""
    from core.v2.state_machine import TaskStatus

    runtime = _get_v2_runtime()

    # 校验状态值
    if status:
        valid = {s.value for s in TaskStatus}
        if status not in valid:
            console.print(f"[red]无效状态: {status}[/red]")
            console.print(f"  可用: {', '.join(sorted(valid))}")
            return

    tasks = runtime.search_tasks(query=query, status=status, limit=limit)

    if not tasks:
        console.print("[yellow]未找到匹配的任务[/yellow]")
        return

    from rich.table import Table
    table = Table(title=f"历史任务 (共 {len(tasks)} 条)")
    table.add_column("ID", style="cyan")
    table.add_column("Goal", style="white")
    table.add_column("Status", style="green")
    table.add_column("Updated", style="magenta")

    for t in tasks:
        status_style = {
            "ready_for_review": "green",
            "failed": "red",
            "cancelled": "yellow",
            "running": "blue",
        }.get(t.status.value, "white")
        table.add_row(
            t.id[:8],
            (t.goal or "")[:50],
            f"[{status_style}]{t.status.value}[/{status_style}]",
            t.updated_at.strftime("%m-%d %H:%M"),
        )

    console.print(table)


@v2.command()
@click.argument("task_id")
def accept(task_id: str):
    """验收通过 — READY_FOR_REVIEW → ACCEPTED"""
    from core.v2.models import Task
    from core.v2.state_machine import TaskStatus

    runtime = _get_v2_runtime()
    task = runtime.load_task(task_id)

    if not task:
        console.print(f"[red]Task {task_id} 不存在[/red]")
        return

    if task.status != TaskStatus.READY_FOR_REVIEW:
        console.print(f"[red]Task 当前状态为 {task.status.value}，不能验收[/red]")
        console.print("只有 READY_FOR_REVIEW 状态的 Task 才能验收")
        return

    task.transition(TaskStatus.ACCEPTED)
    runtime.save_state(task)
    console.print(f"[green]Task {task_id[:8]} 已验收通过![/green]")
    console.print(f"  Goal: {task.goal[:60]}")
    console.print(f"  Status: {task.status.value}")


@v2.command()
@click.argument("task_id")
@click.argument("reason", default="")
def reject(task_id: str, reason: str):
    """拒绝验收 — READY_FOR_REVIEW → REVISION_REQUESTED"""
    from core.v2.models import Task
    from core.v2.state_machine import TaskStatus

    runtime = _get_v2_runtime()
    task = runtime.load_task(task_id)

    if not task:
        console.print(f"[red]Task {task_id} 不存在[/red]")
        return

    if task.status != TaskStatus.READY_FOR_REVIEW:
        console.print(f"[red]Task 当前状态为 {task.status.value}，不能拒绝[/red]")
        return

    task.transition(TaskStatus.REVISION_REQUESTED)
    runtime.save_state(task)
    msg = f"Task {task_id[:8]} 已拒绝" + (f" (原因: {reason})" if reason else "")
    console.print(f"[yellow]{msg}[/yellow]")


@v2.command()
@click.argument("task_id")
def cancel(task_id: str):
    """取消运行中的任务（优先经 daemon，跨进程终止真实进程）"""
    from control.daemon import DaemonLock
    from cli.daemon import _call_daemon_from_info

    lock = DaemonLock()
    running = lock.is_running()
    if running:
        try:
            result = asyncio.run(_call_daemon_from_info(
                {"port": running.port, "token": running.token},
                "task.cancel", {"task_id": task_id},
            ))
            console.print(f"[green]Task {task_id[:8]} 已取消（daemon 已终止进程）[/green]")
            return
        except Exception as e:
            console.print(f"[yellow]daemon 取消失败，回退本地: {e}[/yellow]")

    # 回退：本地 runtime
    runtime = _get_v2_runtime()
    success = asyncio.run(runtime.cancel_task(task_id))
    if success:
        console.print(f"[green]Task {task_id[:8]} 已取消[/green]")
    else:
        console.print(f"[red]Task {task_id} 不存在或无法取消[/red]")


@v2.command()
@click.argument("task_id")
def retry(task_id: str):
    """重试任务"""
    runtime = _get_v2_runtime()
    new_id = asyncio.run(runtime.retry_task(task_id))

    if new_id:
        console.print(f"[green]Task 已重试: {new_id[:8]}[/green]")
    else:
        console.print(f"[red]Task {task_id} 不存在或仍在运行[/red]")


@v2.command()
def approvals():
    """查看待审批的请求"""
    from core.v2.approval import ApprovalManager

    mgr = ApprovalManager()
    pending = mgr.get_pending_requests()

    if not pending:
        console.print("[green]暂无待审批请求[/green]")
        return

    table = Table(title="待审批请求")
    table.add_column("ID", style="cyan")
    table.add_column("Action", style="yellow")
    table.add_column("Target", style="white")
    table.add_column("Risk", style="red")
    table.add_column("Context", style="green")

    for req in pending:
        table.add_row(
            req.id[:8],
            req.action,
            req.target[:40],
            req.risk_level,
            req.context[:40],
        )
    console.print(table)


@v2.command()
@click.option("--host", default="127.0.0.1", help="监听地址")
@click.option("--port", "-p", default=8090, help="监听端口")
def serve(host: str, port: int):
    """启动 v2 Web 监控"""
    import uvicorn
    console.print(f"[green]v2 Monitor: http://{host}:{port}/v2[/green]")
    uvicorn.run("web.v2_app:app", host=host, port=port)


# ── 直接执行入口（用于 --v2 标志） ──────────────

# ── Worker 管理 ─────────────────────────────────

@v2.command()
def workers():
    """列出所有 Worker"""
    from worker.worker_manager import WorkerManager

    mgr = WorkerManager()
    mgr.load_state()

    workers = mgr.list_workers()
    if not workers:
        console.print("[yellow]暂无 Worker[/yellow]")
        return

    # 注册本地 Worker（如果尚未注册）
    if not mgr.local_worker:
        w = mgr.register_local()
        console.print(f"[green]已注册本地 Worker: {w.id[:8]} ({w.name})[/green]")

    table = Table(title="Worker 列表")
    table.add_column("ID", style="cyan")
    table.add_column("Name", style="white")
    table.add_column("Type", style="yellow")
    table.add_column("Status", style="green")
    table.add_column("Load", style="magenta", justify="right")
    table.add_column("Capabilities", style="white")

    for w in mgr.list_workers():
        status_style = {"online": "green", "busy": "yellow", "offline": "red", "unhealthy": "red"}
        caps = ", ".join(w.capabilities[:3])
        if len(w.capabilities) > 3:
            caps += "..."
        table.add_row(
            w.id[:8],
            w.name,
            w.worker_type,
            f"[{status_style.get(w.status, 'white')}]{w.status}[/{status_style.get(w.status, 'white')}]",
            f"{w.current_load}/{w.max_concurrent}",
            caps,
        )
    console.print(table)

    stats = mgr.get_stats()
    console.print(f"\n[bold]统计:[/bold] {stats.total} 总 / {stats.online} 在线 / {stats.offline} 离线 / {stats.busy} 忙碌")


@v2.command()
def worker_start():
    """启动本地 Worker"""
    from worker.worker_manager import WorkerManager
    import asyncio

    mgr = WorkerManager()
    mgr.load_state()

    w = mgr.register_local()
    # 启动心跳
    loop = asyncio.new_event_loop()
    loop.create_task(mgr.start_heartbeat(interval=10))
    console.print(f"[green]Worker 已启动: {w.id[:8]} ({w.name})[/green]")
    console.print(f"  Capabilities: {', '.join(w.capabilities)}")
    console.print(f"  Max concurrent: {w.max_concurrent}")


@v2.command()
def worker_stop():
    """停止本地 Worker"""
    from worker.worker_manager import WorkerManager
    import asyncio

    mgr = WorkerManager()
    mgr.load_state()

    loop = asyncio.new_event_loop()
    loop.run_until_complete(mgr.stop_heartbeat())
    console.print("[yellow]Worker 已停止[/yellow]")


# ── 项目记忆 ─────────────────────────────────

@v2.command()
@click.argument("content")
@click.option("--type", "-t", default="decision", help="记忆类型")
@click.option("--importance", "-i", default=3, help="重要性 1-5")
@click.option("--tags", help="标签，逗号分隔")
def remember(content: str, type: str, importance: int, tags: str | None):
    """记录一条记忆"""
    from core.v2.memory import ProjectMemory
    mem = ProjectMemory()
    tag_list = [t.strip() for t in tags.split(",") if t.strip()] if tags else []
    entry = mem.remember(type, content, tags=tag_list, importance=importance)
    console.print(f"[green]已记录:[/green] [{entry.type}] {entry.content[:60]}")


@v2.command()
@click.argument("query", default="")
@click.option("--limit", "-l", default=10, help="最大条数")
def recall(query: str, limit: int):
    """回忆记忆"""
    from core.v2.memory import ProjectMemory
    mem = ProjectMemory()
    results = mem.recall(query, limit=limit)

    if not results:
        console.print("[yellow]未找到相关记忆[/yellow]")
        return

    from rich.table import Table
    table = Table(title=f"记忆 (找到 {len(results)} 条)")
    table.add_column("Type", style="cyan")
    table.add_column("Content", style="white")
    table.add_column("Importance", style="yellow", justify="right")
    table.add_column("Tags", style="green")

    for e in results:
        table.add_row(
            e.type,
            e.content[:60],
            "★" * e.importance,
            ", ".join(e.tags[:3]),
        )
    console.print(table)


@v2.command()
def memory_stats():
    """记忆统计"""
    from core.v2.memory import ProjectMemory
    mem = ProjectMemory()
    stats = mem.stats()
    console.print(f"[bold]记忆统计:[/bold] 共 {stats['total']} 条")
    for t, count in stats["by_type"].items():
        if count > 0:
            console.print(f"  {t}: {count}")


# ── v2 定时任务 ─────────────────────────────────

def _get_v2_scheduler():
    """获取 v2 调度器（runner 提交 V2 Task）"""
    from core.v2.runtime import V2Runtime
    from core.v2.scheduler import V2Scheduler

    runtime = V2Runtime()

    def _submit(goal: str) -> str:
        return runtime.submit(goal)

    return V2Scheduler(submit=_submit)


@v2.group()
def schedule():
    """管理 V2 定时任务"""


@schedule.command()
@click.argument("prompt")
@click.argument("schedule_expr")
@click.option("-d", "--description", help="任务描述")
def add(prompt: str, schedule_expr: str, description: str | None):
    """添加定时任务 (interval/daily/weekly/hourly)"""
    from scheduler.scheduler import ScheduleParser

    parsed = ScheduleParser.parse(schedule_expr)
    if not parsed:
        console.print(f"[red]无效调度表达式: {schedule_expr}[/red]")
        console.print("支持: interval:300, daily:09:00, weekly:1:09:00, hourly:15")
        return

    desc = description or ScheduleParser.describe(schedule_expr)
    s = _get_v2_scheduler().add(prompt, schedule_expr, desc)
    console.print(f"[green]定时任务已添加:[/green] {s.id}")
    console.print(f"  描述: {desc}")
    console.print(f"  下次运行: {s.next_run}")


@schedule.command(name="list")
def schedule_list():
    """列出所有定时任务"""
    from rich.table import Table
    schedules = _get_v2_scheduler().list()

    if not schedules:
        console.print("[yellow]暂无定时任务[/yellow]")
        return

    table = Table(title="V2 定时任务")
    table.add_column("ID", style="cyan")
    table.add_column("Prompt", style="white")
    table.add_column("Schedule", style="yellow")
    table.add_column("Enabled", style="green")
    table.add_column("Run", style="magenta", justify="right")

    for s in schedules:
        table.add_row(
            s.id, s.prompt[:40],
            s.description or s.schedule,
            "[OK]" if s.enabled else "[-]",
            str(s.run_count),
        )
    console.print(table)


@schedule.command()
@click.argument("schedule_id")
def remove(schedule_id: str):
    """删除定时任务"""
    if _get_v2_scheduler().remove(schedule_id):
        console.print(f"[green]已删除 {schedule_id}[/green]")
    else:
        console.print(f"[red]不存在 {schedule_id}[/red]")


@schedule.command()
@click.argument("schedule_id")
def toggle(schedule_id: str):
    """启用/禁用定时任务"""
    if _get_v2_scheduler().toggle(schedule_id):
        console.print(f"[green]已切换 {schedule_id}[/green]")
    else:
        console.print(f"[red]不存在 {schedule_id}[/red]")


# ── v2 工作流 (DAG) ─────────────────────────────

@v2.group()
def workflow():
    """运行 V2 工作流 (DAG)"""


@workflow.command()
@click.argument("file")
@click.option("--timeout", "-t", default=300, help="单步超时")
def run(file: str, timeout: int):
    """运行工作流文件 (YAML/JSON)"""
    from core.v2.dag import V2DAGScheduler
    from scheduler.dag import load_workflow
    from core.v2.agent_router import ExecutionTier

    try:
        wf = load_workflow(file)
        wf.validate()
    except Exception as e:
        console.print(f"[red]工作流无效: {e}[/red]")
        return

    console.print(f"[bold]运行工作流:[/bold] {wf.name}")
    console.print(f"  步骤数: {len(wf.steps)}")
    for i, level in enumerate(wf.get_levels()):
        console.print(f"    Level {i+1}: {', '.join(s['id'] for s in level)}")

    scheduler = V2DAGScheduler(security=_get_cli_security_enforcer())
    results = asyncio.run(scheduler.run(wf, timeout=timeout))

    from rich.table import Table
    table = Table(title="工作流结果")
    table.add_column("Step", style="cyan")
    table.add_column("Status", style="green")
    table.add_column("Agent", style="yellow")
    table.add_column("Duration", style="magenta", justify="right")

    for step_id, r in results.items():
        style = "green" if r.status == "succeeded" else ("red" if r.status in ("failed", "blocked") else "yellow")
        table.add_row(step_id, f"[{style}]{r.status}[/{style}]", r.agent, f"{r.duration:.1f}s")
    console.print(table)

    progress = scheduler.get_progress(results)
    console.print(
        f"\n[bold]进度:[/bold] {progress['succeeded']} 成功 / {progress['failed']} 失败"
        f" / {progress.get('blocked', 0)} 阻断 / {progress['total']} 总"
    )


@workflow.command()
@click.argument("file")
def validate(file: str):
    """验证工作流定义"""
    from scheduler.dag import load_workflow

    try:
        wf = load_workflow(file)
        wf.validate()
        console.print(f"[green]工作流有效:[/green] {wf.name} ({len(wf.steps)} 步)")
        for i, level in enumerate(wf.get_levels()):
            console.print(f"    Level {i+1}: {', '.join(s['id'] for s in level)}")
    except Exception as e:
        console.print(f"[red]验证失败: {e}[/red]")


async def _cli_approval_handler(attempt, req, check):
    """CLI 交互审批 — 显示风险并询问用户"""
    from rich.panel import Panel as P

    risk_color = {"R3": "yellow", "R4": "red"}.get(req.risk_level, "white")
    console.print(P(
        f"[bold]⚠️  需要安全审批[/bold]\n\n"
        f"[{risk_color}]风险等级: {req.risk_level}[/{risk_color}]\n"
        f"操作: {req.action}\n"
        f"目标: {req.target[:100]}\n"
        f"原因: {req.context[:200]}\n"
        f"Attempt: {req.attempt_id[:8]}",
        title="Supervisor 安全门禁",
        border_style="red",
    ))

    while True:
        choice = input("[approve/reject] > ").strip().lower()
        if choice in ("approve", "a", "y", "yes"):
            console.print("[green]✓ 已批准，继续执行[/green]")
            return True
        elif choice in ("reject", "r", "n", "no"):
            console.print("[red]✗ 已拒绝，停止执行[/red]")
            return False
        else:
            console.print("[yellow]请输入 approve 或 reject[/yellow]")


# ── v2 环境检查 ─────────────────────────────────

@v2.command()
def check():
    """检查 V2 环境配置"""
    console.print("[bold]V2 环境检查[/bold]\n")

    from core.v2.agent_router import AgentRouter
    from core.v2.mtls import CertManager
    from worker.worker_manager import WorkerManager

    v2_dir = os.path.expanduser("~/.supervisor/v2")

    # 1. 数据目录
    console.print("[bold]数据目录:[/bold]")
    console.print(f"  {v2_dir}  [{'OK' if os.path.exists(v2_dir) else 'MISSING'}]")

    # 2. Agent 适配器
    console.print("\n[bold]Agent 适配器:[/bold]")
    router = AgentRouter()
    for a in router.get_adapter_display_names():
        console.print(f"  - {a['display']} ({', '.join(a['capabilities'][:3])})")

    # 3. OpenSSL (mTLS 依赖)
    console.print("\n[bold]OpenSSL:[/bold]")
    if CertManager.check_openssl():
        console.print("  [green]可用[/green] (mTLS 远程 Worker 可用)")
    else:
        console.print("  [yellow]不可用[/yellow] (远程 Worker 测试将跳过)")

    # 4. Worker
    console.print("\n[bold]Worker:[/bold]")
    mgr = WorkerManager()
    mgr.load_state()
    workers = mgr.list_workers()
    if workers:
        online = sum(1 for w in workers if w.status == "online")
        console.print(f"  {len(workers)} 个已注册, {online} 个在线")
    else:
        console.print("  暂无注册 Worker (可用 v2 worker-start 启动)")


# ── v2 调度预览 ─────────────────────────────────

@v2.command()
@click.argument("prompt")
def dispatch(prompt: str):
    """查看任务会被分配给哪个 Agent"""
    from core.v2.agent_router import AgentRouter

    router = AgentRouter()
    caps = router.detect_capabilities(prompt)
    scores = router.score_adapters(caps)

    console.print(f"\n[bold]任务:[/bold] {prompt}")
    console.print(f"[bold]检测能力:[/bold] {', '.join(caps)}\n")

    if not scores:
        console.print("[red]没有可用的 Agent[/red]")
        return

    from rich.table import Table
    table = Table(title="Agent 匹配排名")
    table.add_column("#", style="cyan", width=4)
    table.add_column("Agent", style="yellow")
    table.add_column("Score", style="green", justify="right")
    table.add_column("匹配能力", style="white")
    table.add_column("理由", style="dim")

    for i, s in enumerate(scores, 1):
        table.add_row(
            str(i),
            s.display_name,
            f"{s.score:.2f}",
            ", ".join(s.matched_capabilities),
            s.reason,
        )
    console.print(table)

    best = scores[0]
    console.print(f"\n[green]推荐: {best.display_name}[/green] (score {best.score:.2f})")


# ── v2 仪表盘 ───────────────────────────────────

@v2.command()
def dashboard():
    """启动 V2 实时仪表盘 (Web)"""
    console.print("[yellow]V2 TUI 仪表盘尚未实现，使用 Web 仪表盘代替:[/yellow]")
    console.print("  python -m cli.main v2 serve")
    console.print("  或访问 http://127.0.0.1:8090/v2")


# ── v2 插件 ─────────────────────────────────────

@v2.group()
def plugin():
    """管理插件 (适配器扩展)"""


@plugin.command(name="list")
def plugin_list():
    """列出已加载的插件"""
    from core.plugin import PluginManager

    mgr = PluginManager()
    mgr.load_all()
    plugins = mgr.list_plugins()

    if not plugins:
        console.print("[yellow]暂无插件[/yellow]")
        return

    from rich.table import Table
    table = Table(title="插件列表")
    table.add_column("Name", style="cyan")
    table.add_column("Version", style="green")
    table.add_column("Description", style="white")

    for name, info in sorted(plugins.items()):
        table.add_row(name, info.version, info.description)
    console.print(table)


@plugin.command()
@click.argument("plugin_name")
def info(plugin_name: str):
    """查看插件详情"""
    from core.plugin import PluginManager

    mgr = PluginManager()
    mgr.load_all()
    manifest = mgr.get_manifest(plugin_name)

    if not manifest:
        console.print(f"[red]插件 {plugin_name} 未找到[/red]")
        return

    info = manifest.info
    console.print(f"[bold]{info.name}[/bold] v{info.version}")
    console.print(f"  描述: {info.description}")
    console.print(f"  适配器: {len(manifest.adapters)}")
    console.print(f"  安全规则: {len(manifest.security_rules)}")


async def run_v2(goal: str, timeout: int = 300) -> dict:
    """--v2 标志的入口"""
    from core.v2.runtime import V2Runtime as V2RuntimeCls
    rt = V2RuntimeCls()
    rt.set_approval_handler(_cli_approval_handler)
    result = await rt.run(goal, timeout=timeout)
    return {
        "task_id": result.task_id,
        "status": result.status,
        "steps": len(result.steps),
        "events": len(result.events),
        "duration": round(result.duration, 1),
    }