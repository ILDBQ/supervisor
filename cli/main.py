"""CLI 入口 — 命令行交互界面"""

from __future__ import annotations

import asyncio
import sys

import click
from click import Command as _ClickCmd
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.prompt import Prompt, Confirm
from rich.markdown import Markdown
from rich.layout import Layout
from rich.live import Live

from core.supervisor import Supervisor
from core.task import Task, TaskStatus
from core.security import SecurityGate, SecurityAction, ApprovalResult, SecurityCheckResult
from adapters.registry import AdapterRegistry
from config.settings import Settings


console = Console()
err_console = Console(stderr=True)


def _get_supervisor() -> Supervisor:
    """初始化并返回 Supervisor 实例"""
    settings = Settings.get_instance()
    registry = AdapterRegistry()
    registry.load_defaults()
    security = SecurityGate()
    supervisor = Supervisor(
        registry=registry,
        settings=settings,
        security_gate=security,
    )
    supervisor.set_user_approval_callback(_user_approval_handler)
    return supervisor


async def _user_approval_handler(
    task: Task,
    findings: list[SecurityCheckResult],
    result,
) -> ApprovalResult:
    """处理用户审批的交互式回调"""
    console.print()
    console.print(Panel(
        "[bold red]! 安全门禁拦截[/bold red]\n\n"
        f"任务 [bold]{task.id}[/bold] 触发了安全检查，需要你的审批。",
        border_style="red",
    ))

    # 显示被拦截的操作
    block_table = Table(title="[red]阻断操作[/red]", box=None)
    block_table.add_column("操作", style="red")
    block_table.add_column("详情")
    warn_table = Table(title="[yellow]警告操作[/yellow]", box=None)
    warn_table.add_column("操作", style="yellow")
    warn_table.add_column("详情")

    has_block = False
    has_warn = False
    for f in findings:
        if f.action == SecurityAction.BLOCK:
            has_block = True
            block_table.add_row(f.match, f.details)
        elif f.action == SecurityAction.WARN:
            has_warn = True
            warn_table.add_row(f.match, f.details)

    if has_block:
        console.print(block_table)
    if has_warn:
        console.print(warn_table)

    # 显示输出预览
    if result.output:
        preview = result.output[:500]
        if len(result.output) > 500:
            preview += "..."
        console.print(Panel(
            Markdown(preview),
            title="输出预览",
            border_style="blue",
        ))

    # 用户选择
    console.print()
    choice = Prompt.ask(
        "请选择操作",
        choices=["approve", "reject", "view", "help"],
        default="reject",
    )

    if choice == "approve":
        return ApprovalResult.APPROVED
    elif choice == "reject":
        return ApprovalResult.REJECTED
    elif choice == "view":
        console.print(Panel(
            Markdown(result.output),
            title="完整输出",
            border_style="green",
        ))
        final = Prompt.ask(
            "看完后请选择", choices=["approve", "reject"], default="reject"
        )
        return ApprovalResult.APPROVED if final == "approve" else ApprovalResult.REJECTED
    else:
        console.print("[yellow]可用操作:[/yellow]")
        console.print("  [green]approve[/green] - 批准执行")
        console.print("  [red]reject[/red] - 拒绝执行")
        console.print("  [blue]view[/blue] - 查看完整输出")
        final = Prompt.ask(
            "请选择", choices=["approve", "reject"], default="reject"
        )
        return ApprovalResult.APPROVED if final == "approve" else ApprovalResult.REJECTED


@click.group()
@click.version_option(version="0.2.0")
@click.option("--v2", is_flag=True, help="使用 v2 执行路径（推荐）")
@click.option("--legacy", is_flag=True, help="显式使用 legacy 执行路径（维护模式）")
@click.pass_context
def cli(ctx, v2: bool, legacy: bool):
    """Supervisor Agent - 智能多 Agent 监督调度系统"""
    # 参数冲突：--v2 与 --legacy 不能同时指定
    if v2 and legacy:
        from click import UsageError
        raise UsageError("参数冲突: --v2 与 --legacy 不能同时指定")

    ctx.ensure_object(dict)
    ctx.obj["v2"] = v2
    ctx.obj["legacy"] = legacy or (not v2)  # 默认走 legacy

    # Legacy 模式入口：打印一次维护模式提示（到 stderr，不污染 stdout）
    if ctx.obj["legacy"]:
        _print_legacy_notice()

    # 注册 v2 命令组（首次调用时，非 --v2 模式下）
    if not getattr(cli, '_v2_registered', False):
        try:
            from cli.v2 import v2 as v2_group
            # 以 v2- 前缀注册，避免冲突
            for name, cmd in v2_group.commands.items():
                if name not in ('run', 'status', 'show'):
                    cli.add_command(cmd)
            cli._v2_registered = True
        except ImportError:
            pass


# 记录是否已打印 legacy 提示（每个进程只打印一次）
_legacy_notice_printed = False


def _print_legacy_notice() -> None:
    """打印一次温和的 legacy 维护模式提示（到 stderr，不污染 stdout 自动化输出）"""
    global _legacy_notice_printed
    if _legacy_notice_printed:
        return
    _legacy_notice_printed = True
    import sys as _sys
    _sys.stderr.write(
        "[maintenance] legacy 执行路径处于维护模式，不再增加新功能。"
        "新任务请使用 `supervisor --v2 run ...`。\n"
    )


@cli.command()
@click.argument("prompt", required=False)
@click.option("-d", "--description", help="任务描述")
@click.option("--no-security", is_flag=True, help="跳过安全审查")
@click.option("--agent", "-a", help="指定工具 (claude_code, codex, opencode)")
@click.pass_context
def run(ctx, prompt: str | None, description: str | None, no_security: bool, agent: str | None):
    """运行一个任务"""
    # v2 路径
    if ctx.obj.get("v2"):
        from cli.v2 import run_v2
        if not prompt and not sys.stdin.isatty():
            prompt = sys.stdin.read().strip()
        if not prompt:
            prompt = Prompt.ask("请输入任务描述")
        console.print(Panel(
            f"[bold]v2 目标:[/bold] {prompt[:100]}",
            title="Supervisor Agent v2",
            border_style="cyan",
        ))
        result = asyncio.run(run_v2(prompt))
        console.print(f"[green]Task: {result['task_id'][:8]} | Status: {result['status']} | "
                      f"Duration: {result['duration']}s[/green]")
        return

    # Legacy 路径 — 打印一次维护模式提示
    _print_legacy_notice()

    if not prompt and not sys.stdin.isatty():
        prompt = sys.stdin.read().strip()

    if not prompt:
        prompt = Prompt.ask("请输入任务描述")

    console.print(Panel(
        f"[bold]任务:[/bold] {prompt[:100]}{'...' if len(prompt) > 100 else ''}",
        title="Supervisor Agent",
        border_style="cyan",
    ))

    supervisor = _get_supervisor()
    task = supervisor.create_task(prompt, description or "")
    if agent:
        task.metadata["force_agent"] = agent

    result = asyncio.run(supervisor.run_task(task))

    if result.status == TaskStatus.COMPLETED:
        console.print(f"\n[green][OK] 任务完成![/green] (ID: {result.id}, Agent: {result.agent})")
        if result.result:
            console.print(Panel(
                Markdown(result.result[:1000]),
                title="结果",
                border_style="green",
            ))
    elif result.status == TaskStatus.REJECTED:
        console.print(f"\n[red][X] 任务被拒绝: {result.error}[/red]")
    elif result.status == TaskStatus.FAILED:
        console.print(f"\n[red][X] 任务失败: {result.error}[/red]")
    else:
        console.print(f"\n[yellow][!] 任务结束状态: {result.status}[/yellow]")


@cli.command()
@click.argument("prompts", nargs=-1)
@click.option("--max-parallel", default=3, help="最大并行任务数")
@click.option("-f", "--file", "input_file", help="从文件读取任务列表")
def batch(prompts: list[str], max_parallel: int, input_file: str | None):
    """批量执行多个任务"""
    from scheduler.parallel import BatchProgress

    # 支持从文件读取任务列表
    if input_file:
        with open(input_file, "r", encoding="utf-8") as f:
            prompts = [line.strip() for line in f if line.strip()]

    if not prompts:
        console.print("[red]没有任务输入[/red]")
        console.print("用法: supervisor batch \"任务1\" \"任务2\" [...]")
        console.print("  或: supervisor batch -f tasks.txt")
        return

    console.print(f"[bold]批量执行 {len(prompts)} 个任务[/bold] (并行: {max_parallel})")

    supervisor = _get_supervisor()

    def _show_progress(progress: BatchProgress):
        console.print(f"  {progress}", end="\r")

    tasks = asyncio.run(
        supervisor.run_batch(
            list(prompts),
            max_concurrent=max_parallel,
            progress_callback=_show_progress,
        )
    )

    console.print()  # 换行

    table = Table(title="批量任务结果")
    table.add_column("ID", style="cyan")
    table.add_column("Prompt", style="white")
    table.add_column("Agent", style="yellow")
    table.add_column("Status", style="green")
    table.add_column("用时", style="magenta")

    for t in tasks:
        elapsed = ""
        if t.created_at and t.updated_at:
            secs = (t.updated_at - t.created_at).total_seconds()
            elapsed = f"{secs:.1f}s"

        status_style = {
            TaskStatus.COMPLETED: "green",
            TaskStatus.FAILED: "red",
            TaskStatus.REJECTED: "red",
        }.get(t.status, "yellow")
        status_text = {
            TaskStatus.COMPLETED: "[OK] 完成",
            TaskStatus.FAILED: "[X] 失败",
            TaskStatus.REJECTED: "[-] 拒绝",
        }.get(t.status, str(t.status))
        table.add_row(
            t.id,
            t.prompt[:40] + ("..." if len(t.prompt) > 40 else ""),
            t.agent or "-",
            f"[{status_style}]{status_text}[/{status_style}]",
            elapsed,
        )

    console.print(table)

    # 汇总
    summary = {"OK": 0, "FAIL": 0, "REJ": 0}
    for t in tasks:
        if t.status == TaskStatus.COMPLETED:
            summary["OK"] += 1
        elif t.status == TaskStatus.FAILED:
            summary["FAIL"] += 1
        elif t.status == TaskStatus.REJECTED:
            summary["REJ"] += 1
    console.print(
        f"\n[bold]汇总:[/bold] "
        f"[green]{summary['OK']} OK[/green] / "
        f"[red]{summary['FAIL']} FAIL[/red] / "
        f"[yellow]{summary['REJ']} REJ[/yellow]"
    )


@cli.command()
def status():
    """查看 Supervisor 状态"""
    supervisor = _get_supervisor()
    summary = supervisor.summary()

    console.print(Panel(
        f"[bold]任务统计[/bold]\n\n"
        f"总任务: {summary['total']}\n"
        f"[green]完成: {summary['completed']}[/green]\n"
        f"[red]失败: {summary['failed']}[/red]\n"
        f"[blue]运行中: {summary['running']}[/blue]\n"
        f"待处理: {summary['pending']}\n"
        f"[yellow]待审批: {summary['awaiting_user']}[/yellow]",
        title="Supervisor Status",
        border_style="cyan",
    ))

    # 显示数据库统计
    try:
        db_stats = supervisor.repository.count_by_status()
        if db_stats:
            stats_str = " | ".join(
                f"[green]{s}[/green]: {c}" if s == "completed" else
                f"[red]{s}[/red]: {c}" if s in ("failed", "rejected") else
                f"[yellow]{s}[/yellow]: {c}"
                for s, c in sorted(db_stats.items())
            )
            console.print(f"[bold]持久化存储:[/bold] {stats_str}")
    except Exception:
        pass

    # 显示已注册的适配器
    table = Table(title="已注册适配器")
    table.add_column("名称", style="cyan")
    table.add_column("能力", style="green")
    table.add_column("负载", style="yellow")
    table.add_column("状态")

    for adapter in supervisor.registry.get_all():
        caps = ", ".join(c.name for c in adapter.capabilities)
        load = supervisor.dispatcher.get_load_report().get(adapter.name, 0)
        load_str = f"[yellow]{load}[/yellow]" if load > 0 else "-"
        table.add_row(adapter.display_name, caps, load_str, "[OK] 就绪")

    console.print(table)


@cli.command()
@click.argument("task_id", required=False)
def show(task_id: str | None):
    """查看任务详情"""
    if not task_id:
        task_id = Prompt.ask("请输入任务 ID")

    supervisor = _get_supervisor()
    task = supervisor.get_task(task_id)

    if not task:
        console.print(f"[red]任务 {task_id} 不存在[/red]")
        return

    console.print(Panel(
        Markdown(f"**ID**: {task.id}\n"
                 f"**Prompt**: {task.prompt}\n"
                 f"**Agent**: {task.agent or '-'}\n"
                 f"**Status**: {task.status}\n"
                 f"**Retry**: {task.retry_count}\n"
                 f"**Error**: {task.error or '-'}\n"
                 f"**Created**: {task.created_at.isoformat()}\n"
                 f"**Updated**: {task.updated_at.isoformat()}"),
        title="任务详情",
        border_style="cyan",
    ))

    if task.result:
        console.print(Panel(
            Markdown(task.result[:2000]),
            title="输出",
            border_style="green",
        ))


@cli.command()
@click.argument("task_id", required=False)
def cancel(task_id: str | None):
    """取消正在运行的任务"""
    if not task_id:
        task_id = Prompt.ask("请输入任务 ID")

    supervisor = _get_supervisor()
    task = supervisor.get_task(task_id)

    if not task:
        console.print(f"[red]任务 {task_id} 不存在[/red]")
        return

    if task.status not in (TaskStatus.RUNNING, TaskStatus.REVIEWING, TaskStatus.AWAITING_USER):
        console.print(f"[yellow]任务 {task_id} 当前状态为 {task.status.value}，无法取消[/yellow]")
        return

    confirm = Confirm.ask(f"确定要取消任务 {task_id[:8]}?")
    if not confirm:
        console.print("[yellow]已取消[/yellow]")
        return

    success = asyncio.run(supervisor.cancel_task(task_id))
    if success:
        console.print(f"[green]任务 {task_id} 已取消[/green]")
    else:
        console.print(f"[red]取消任务失败[/red]")


@cli.command()
def list():
    """列出所有任务"""
    supervisor = _get_supervisor()
    tasks = supervisor.list_tasks()

    if not tasks:
        console.print("[yellow]暂无任务[/yellow]")
        return

    table = Table(title="任务列表")
    table.add_column("ID", style="cyan")
    table.add_column("Prompt", style="white")
    table.add_column("Agent", style="yellow")
    table.add_column("Status", style="green")
    table.add_column("Retry", style="magenta")

    for t in tasks[-20:]:  # 最近 20 条
        status_style = {
            TaskStatus.COMPLETED: "green",
            TaskStatus.FAILED: "red",
            TaskStatus.RUNNING: "blue",
            TaskStatus.AWAITING_USER: "yellow",
        }.get(t.status, "white")
        table.add_row(
            t.id,
            t.prompt[:50] + ("..." if len(t.prompt) > 50 else ""),
            t.agent or "-",
            f"[{status_style}]{t.status.value}[/{status_style}]",
            str(t.retry_count),
        )

    console.print(table)


@cli.command()
def check():
    """检查环境配置"""
    console.print("[bold]环境检查[/bold]\n")

    from adapters.registry import AdapterRegistry
    registry = AdapterRegistry()
    registry.load_defaults()

    table = Table(title="工具可用性")
    table.add_column("工具", style="cyan")
    table.add_column("CLI 路径", style="white")
    table.add_column("状态", style="green")
    table.add_column("能力", style="yellow")

    import asyncio

    async def _check():
        for adapter in registry.get_all():
            health = await adapter.health_check()
            status = "[OK] 可用" if health else "[X] 不可用"
            caps = ", ".join(c.name for c in adapter.capabilities)
            cmd = getattr(adapter, "_command", adapter.name)
            table.add_row(adapter.display_name, str(cmd), status, caps)
        console.print(table)

    asyncio.run(_check())

    # 显示配置信息
    settings = Settings.get_instance()
    console.print(f"\n[bold]配置文件:[/bold] {settings.config_path}")
    console.print(f"[bold]工作目录:[/bold] {settings.work_dir}")
    console.print(f"[bold]日志目录:[/bold] {settings.log_dir}")


@cli.command()
@click.argument("task_id")
@click.argument("prompt", required=False)
def retry(task_id: str, prompt: str | None):
    """重试一个失败的任务"""
    supervisor = _get_supervisor()
    task = supervisor.get_task(task_id)

    if not task:
        console.print(f"[red]任务 {task_id} 不存在[/red]")
        return

    if task.status not in (TaskStatus.FAILED, TaskStatus.REJECTED):
        console.print(f"[yellow]任务 {task_id} 状态为 {task.status}，无需重试[/yellow]")
        return

    if prompt:
        task.prompt = prompt

    task.retry_count = 0
    task.error = None
    task.result = None
    task.status = TaskStatus.PENDING

    console.print(f"[bold]重试任务: {task_id}[/bold]")
    result = asyncio.run(supervisor.run_task(task))

    if result.status == TaskStatus.COMPLETED:
        console.print(f"\n[green][OK] 重试成功![/green]")
    else:
        console.print(f"\n[red][X] 重试失败: {result.error}[/red]")


@cli.command()
@click.option("--limit", "-l", default=20, help="显示条数")
@click.option("--query", "-q", help="搜索关键词")
@click.option("--status", "-s", "filter_status", help="按状态筛选")
def history(limit: int, query: str | None, filter_status: str | None):
    """查看历史任务"""
    supervisor = _get_supervisor()
    repo = supervisor.repository

    if query:
        tasks = repo.search(query, limit=limit)
    elif filter_status:
        try:
            status = TaskStatus(filter_status)
            tasks = repo.load_by_status(status, limit=limit)
        except ValueError:
            console.print(f"[red]无效的状态: {filter_status}[/red]")
            console.print(f"可用状态: {', '.join(s.value for s in TaskStatus)}")
            return
    else:
        tasks = repo.load_recent(limit=limit)

    if not tasks:
        console.print("[yellow]暂无历史任务[/yellow]")
        return

    table = Table(title=f"历史任务 ({len(tasks)} 条)")
    table.add_column("ID", style="cyan")
    table.add_column("Prompt", style="white")
    table.add_column("Agent", style="yellow")
    table.add_column("Status", style="green")
    table.add_column("时间", style="magenta")

    for t in tasks:
        status_style = {
            TaskStatus.COMPLETED: "green",
            TaskStatus.FAILED: "red",
            TaskStatus.REJECTED: "red",
            TaskStatus.RUNNING: "blue",
            TaskStatus.AWAITING_USER: "yellow",
        }.get(t.status, "white")
        time_str = t.created_at.strftime("%m-%d %H:%M")
        table.add_row(
            t.id,
            t.prompt[:50] + ("..." if len(t.prompt) > 50 else ""),
            t.agent or "-",
            f"[{status_style}]{t.status.value}[/{status_style}]",
            time_str,
        )

    console.print(table)
    console.print(f"\n数据库位置: {repo._db_path}")


@cli.command()
@click.argument("prompt", required=False)
def dispatch(prompt: str | None):
    """查看任务会被分配给哪个工具"""
    if not prompt:
        prompt = Prompt.ask("请输入任务描述")

    from scheduler.dispatcher import Dispatcher
    from adapters.registry import AdapterRegistry
    from config.settings import Settings

    settings = Settings.get_instance()
    registry = AdapterRegistry()
    registry.load_defaults()
    dispatcher = Dispatcher(registry, settings)

    capabilities = dispatcher._detect_capabilities(prompt)
    console.print(f"\n[bold]任务:[/bold] {prompt}")
    console.print(f"[bold]检测到能力:[/bold] [green]{', '.join(capabilities)}[/green]\n")

    # 显示所有工具的评分
    table = Table(title="工具评分排名")
    table.add_column("排名", style="cyan")
    table.add_column("工具", style="yellow")
    table.add_column("评分", style="green")
    table.add_column("匹配能力", style="white")
    table.add_column("原因")

    # 模拟评分
    enabled_tools = settings.get_enabled_tools()
    enabled_names = {name for name, _ in enabled_tools}

    scores = []
    for adapter in registry.get_all():
        if adapter.name not in enabled_names:
            continue
        score, matched, reason = dispatcher._score_adapter(adapter, capabilities)
        scores.append((adapter, score, matched, reason))

    scores.sort(key=lambda x: x[1], reverse=True)

    for i, (adapter, score, matched, reason) in enumerate(scores, 1):
        score_str = f"[green]{score}[/green]" if score > 0 else f"[red]{score}[/red]"
        matched_str = ", ".join(matched) if matched else "-"
        table.add_row(
            f"#{i}",
            adapter.display_name,
            score_str,
            matched_str,
            reason,
        )

    console.print(table)

    # 显示最终选择
    best = dispatcher.select_adapter(prompt)
    if best:
        console.print(f"\n[bold green]>> 选择: {best.display_name}[/bold green]")
    else:
        console.print("\n[red]>> 没有可用工具[/red]")


@cli.command()
def dashboard():
    """打开实时监控仪表盘 (TUI)"""
    from cli.dashboard import run_dashboard
    run_dashboard()


@cli.command()
@click.option("--host", default="127.0.0.1", help="监听地址")
@click.option("--port", "-p", default=8080, help="监听端口")
def serve(host: str, port: int):
    """启动 Web UI 仪表盘"""
    from web.app import run
    run(host=host, port=port)


# ── 定时任务 ──────────────────────────────────────

@cli.group()
def schedule():
    """管理定时任务"""


@schedule.command()
@click.argument("prompt")
@click.argument("schedule_expr")
@click.option("-d", "--description", help="任务描述")
def add(prompt: str, schedule_expr: str, description: str | None):
    """添加定时任务

    SCHEDULE_EXPR 格式:
    - interval:300   (每300秒)
    - daily:09:00    (每天9:00)
    - weekly:1:09:00 (每周一9:00, 0=周一)
    - hourly:15      (每15分钟)
    """
    from scheduler.scheduler import TaskScheduler, ScheduleParser

    # 验证表达式
    parsed = ScheduleParser.parse(schedule_expr)
    if not parsed:
        console.print(f"[red]无效的调度表达式: {schedule_expr}[/red]")
        console.print("支持格式: interval:300, daily:09:00, weekly:1:09:00, hourly:15")
        return

    desc = description or ScheduleParser.describe(schedule_expr)

    scheduler = TaskScheduler(runner=lambda p: None)
    s = scheduler.add(prompt, schedule_expr, desc)
    console.print(f"[green]定时任务已添加:[/green]")
    console.print(f"  ID: {s.id}")
    console.print(f"  描述: {desc}")
    console.print(f"  下次运行: {s.next_run}")


@schedule.command(name="list")
def schedule_list():
    """列出所有定时任务"""
    from scheduler.scheduler import TaskScheduler

    scheduler = TaskScheduler(runner=lambda p: None)
    schedules = scheduler.list()

    if not schedules:
        console.print("[yellow]暂无定时任务[/yellow]")
        return

    from rich.table import Table
    table = Table(title="定时任务列表")
    table.add_column("ID", style="cyan")
    table.add_column("Prompt", style="white")
    table.add_column("Schedule", style="yellow")
    table.add_column("Enabled", style="green")
    table.add_column("Run Count", style="magenta")
    table.add_column("Next Run", style="blue")

    for s in schedules:
        table.add_row(
            s.id,
            s.prompt[:40] + ("..." if len(s.prompt) > 40 else ""),
            s.description or s.schedule,
            "[OK]" if s.enabled else "[-]",
            str(s.run_count),
            s.next_run[:16] if s.next_run else "-",
        )

    console.print(table)


@schedule.command()
@click.argument("schedule_id")
def remove(schedule_id: str):
    """删除定时任务"""
    from scheduler.scheduler import TaskScheduler

    scheduler = TaskScheduler(runner=lambda p: None)
    if scheduler.remove(schedule_id):
        console.print(f"[green]定时任务 {schedule_id} 已删除[/green]")
    else:
        console.print(f"[red]定时任务 {schedule_id} 不存在[/red]")


@schedule.command()
@click.argument("schedule_id")
def toggle(schedule_id: str):
    """启用/禁用定时任务"""
    from scheduler.scheduler import TaskScheduler

    scheduler = TaskScheduler(runner=lambda p: None)
    if scheduler.toggle(schedule_id):
        s = scheduler.store.load(schedule_id)
        status = "已启用" if s and s.enabled else "已禁用"
        console.print(f"[green]定时任务 {schedule_id} {status}[/green]")
    else:
        console.print(f"[red]定时任务 {schedule_id} 不存在[/red]")


# ── 工作流 / DAG ─────────────────────────────────

@cli.group()
def workflow():
    """管理工作流 (DAG)"""


@workflow.command()
@click.argument("file")
def run(file: str):
    """运行工作流文件 (YAML/JSON)

    YAML 格式示例:
        name: "代码审查"
        steps:
          - id: scan
            prompt: "扫描代码"
          - id: lint
            prompt: "代码风格检查"
            depends_on: [scan]
          - id: report
            prompt: "生成报告"
            depends_on: [lint]
    """
    from scheduler.dag import load_workflow, DAGScheduler

    try:
        wf = load_workflow(file)
    except Exception as e:
        console.print(f"[red]加载工作流失败: {e}[/red]")
        return

    console.print(f"[bold]运行工作流:[/bold] {wf.name}")
    console.print(f"  步骤数: {len(wf.steps)}")

    levels = wf.get_levels()
    console.print(f"  执行层级: {len(levels)}")
    for i, level in enumerate(levels):
        ids = [s["id"] for s in level]
        console.print(f"    Level {i+1}: {', '.join(ids)}")

    import asyncio
    scheduler = DAGScheduler(runner=lambda p: p)
    run_result = asyncio.run(scheduler.run(wf))

    console.print(f"\n[bold]工作流完成:[/bold] {run_result.status}")
    for sid, result in run_result.results.items():
        status_style = "green" if result.status == "completed" else "red"
        icon = "[OK]" if result.status == "completed" else "[X]"
        console.print(f"  {icon} [{status_style}]{sid}: {result.status}[/{status_style}]")


@workflow.command()
@click.argument("file")
def validate(file: str):
    """验证工作流定义文件"""
    from scheduler.dag import load_workflow

    try:
        wf = load_workflow(file)
        wf.validate()
        levels = wf.get_levels()
        console.print(f"[green]工作流定义有效[/green]")
        console.print(f"  名称: {wf.name}")
        console.print(f"  步骤数: {len(wf.steps)}")
        console.print(f"  执行层级: {len(levels)}")
        for i, level in enumerate(levels):
            ids = [s["id"] for s in level]
            console.print(f"    Level {i+1}: {', '.join(ids)}")
    except Exception as e:
        console.print(f"[red]验证失败: {e}[/red]")


@workflow.command()
def list():
    """列出最近运行的工作流"""
    from scheduler.dag import DAGScheduler

    scheduler = DAGScheduler(runner=lambda p: p)
    runs = scheduler.list_runs()

    if not runs:
        console.print("[yellow]暂无工作流运行记录[/yellow]")
        return

    for run in runs[-10:]:
        p = run.progress
        console.print(f"  {run.id} | {run.name} | {run.status} | {p['pct']}%")


# ── 插件管理 ─────────────────────────────────────

@cli.group()
def plugin():
    """管理插件"""


@plugin.command()
def list():
    """列出所有已加载的插件"""
    from core.plugin import PluginManager

    mgr = PluginManager()
    mgr.load_all()
    plugins = mgr.list_plugins()

    if not plugins:
        console.print("[yellow]暂无已加载的插件[/yellow]")
        return

    from rich.table import Table
    table = Table(title="插件列表")
    table.add_column("Name", style="cyan")
    table.add_column("Version", style="green")
    table.add_column("Description", style="white")
    table.add_column("Author", style="yellow")

    for name, info in sorted(plugins.items()):
        table.add_row(
            name,
            info.version,
            info.description,
            info.author or "-",
        )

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
    console.print(f"[bold]插件:[/bold] {info.name} v{info.version}")
    console.print(f"  描述: {info.description}")
    console.print(f"  作者: {info.author or '-'}")
    console.print(f"  状态: {'[OK] 已启用' if info.enabled else '[-] 已禁用'}")

    if manifest.adapters:
        console.print(f"\n[bold]注册适配器:[/bold]")
        for a in manifest.adapters:
            caps = ", ".join(c.name for c in a.capabilities)
            console.print(f"  - {a.display_name} ({caps})")

    if manifest.security_rules:
        console.print(f"\n[bold]注册安全规则:[/bold] {len(manifest.security_rules)} 条")


@plugin.command()
@click.argument("path", default="")
def discover(path: str):
    """发现可用插件"""
    from core.plugin import PluginManager

    dirs = [path] if path else None
    mgr = PluginManager(plugin_dirs=dirs)
    found = mgr.discover()

    if not found:
        console.print("[yellow]未发现插件[/yellow]")
        console.print(f"  搜索目录: {mgr.plugin_dirs}")
        return

    console.print(f"[green]发现 {len(found)} 个插件:[/green]")
    for f in found:
        console.print(f"  - {f}")


if __name__ == "__main__":
    cli()