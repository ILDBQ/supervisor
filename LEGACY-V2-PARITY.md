# Legacy → V2 功能对等矩阵

**日期：** 2026-08-06  
**目的：** 门槛 4（Legacy 常用命令在 V2 中达到功能对等）的工作基线  
**原则：** 功能开发只进 V2；Legacy 只修严重 Bug。

---

## 对等矩阵

| # | Legacy 命令 | V2 状态 | 对等度 | 迁移优先级 | 说明 |
|---|------------|---------|--------|-----------|------|
| 1 | `run` | ✅ 有 `v2 run` | **对等** | — | 已接通真实 Agent 路由 + 安全审批 |
| 2 | `batch` | ✅ 有 `v2 batch` | **对等** | 🥇 P1 ✅ | runtime.run_batch + CLI + 8 tests |
| 3 | `cancel` | ✅ 有 `v2 cancel` | **对等** | 🥈 P2 ✅ | submit/cancel_task + 9 tests |
| 4 | `retry` | ✅ 有 `v2 retry` | **对等** | 🥈 P2 ✅ | retry_task 复用 id + 9 tests |
| 5 | `history` | ✅ 有 `v2 history` | **对等** | 🥉 P3 ✅ | search_tasks 筛选 + 9 tests |
| 6 | `schedule` | ✅ 有 `v2 schedule` | **对等** | 🏅 P4 ✅ | V2Scheduler 复用解析 + 7 tests |
| 7 | `workflow`(DAG) | ✅ 有 `v2 workflow` | **对等** | 🏅 P4 ✅ | V2DAGScheduler 并行依赖 + 9 tests |
| 8 | `status` | ✅ 有 `v2 status` | **对等** | — | 含 Worker 状态 |
| 9 | `show` | ✅ 有 `v2 show` | **对等** | — | 查看任务详情 |
| 10 | `list` | 🟡 `v2 status` 兜底 | **部分** | — | 无独立 list，status 可列出任务 |
| 11 | `check` | ✅ 有 `v2 check` | **对等** | P5 ✅ | 环境自检（目录/Agent/OpenSSL/Worker） |
| 12 | `dispatch` | ✅ 有 `v2 dispatch` | **对等** | P5 ✅ | Agent 匹配排名（能力检测+评分） |
| 13 | `dashboard` | 🟡 有 `v2 dashboard` | **部分** | P5 | 引导到 v2 Web (serve)，无独立 TUI |
| 14 | `serve` | ✅ 有 `v2 serve` | **对等** | — | v2 Web 仪表盘 |
| 15 | `plugin` | ✅ 有 `v2 plugin` | **对等** | P5 ✅ | list/info |

## V2 独有能力（Legacy 没有）

| V2 命令 | 能力 | 备注 |
|---------|------|------|
| `accept` / `reject` | 验收闭环 (READY_FOR_REVIEW → ACCEPTED) | 设计文档核心 |
| `approvals` | 审批队列查看 | |
| `workers` / `worker_start` / `worker_stop` | Worker 管理 | |
| `remember` / `recall` / `memory_stats` | 项目长期记忆 | |

---

## 迁移顺序（用户已定）

```
P1 batch → P2 cancel/retry → P3 history → P4 schedule + DAG → P5 其余
```

### P1: `batch`（并行批量执行）

**现状：** V2 runtime `_execute_steps` 顺序执行，无并行。
**目标：** `v2 batch "A" "B" "C" -P 3` 并行执行，复用 ParallelScheduler 思路。
**方案：**
- runtime 增加 `run_batch(goals, max_concurrent)`，用 `asyncio.gather` + 信号量
- 每个 goal 走 `run()` 完整流程（含安全审批）
- CLI `v2 batch` 命令，`-P` 并发参数
- 测试：并行度、结果聚合、单任务失败不影响其他

### P2: `cancel` + `retry`

**现状：** runtime 无 cancel/retry；底层 ProcessWrapper/Executor 有 cancel。
**目标：**
- `v2 cancel <task_id>`：终止运行中任务，状态 → CANCELLED
- `v2 retry <task_id>`：生成新 Plan (version+1)，重新入队
**方案：**
- runtime 维护 `_running_attempts: dict[task_id, CancellationToken]`
- cancel 通过 ProcessWrapper/Executor 终止进程树
- retry 复用 `run()`，但 task.id 复用 + 状态重置

### P3: `history`

**现状：** V2 用 SQLAlchemy 持久化，但无历史查询 CLI。
**目标：** `v2 history --limit 50 --status failed --query "扫描"`
**方案：**
- 复用 `DatabaseRepository.list_tasks()` / 新增筛选
- CLI `v2 history` 命令

### P4: `schedule` + `workflow` (DAG)

**现状：** legacy 有完整实现，V2 无。
**目标：** 把调度接入 V2 领域模型（Step 级调度）。
**方案：**
- V2 定时任务：`v2 schedule add "daily:09:00" "目标"` → 生成 Task 入队
- V2 DAG：复用 legacy `scheduler/dag.py` 逻辑，但产出 V2 Step 依赖

### P5: `check` / `dispatch` / `dashboard` / `plugin`

低优先，等 P1-P4 完成后再评估。

---

## 验收标准（门槛 4 全绿）

1. 上述迁移顺序中每个命令都有 V2 实现 + CLI 入口
2. 每个命令有测试（并入 CI 全套件）
3. `v2 batch/cancel/retry/history/schedule/workflow` 行为与 legacy 对应命令等价
4. CI 全部通过
5. 通过后更新本矩阵：缺失项 → 对等

---

## 备注

- `run` / `status` / `show` / `serve` 已对等，无需迁移。
- V2 的验收（accept/reject）、记忆、Worker 管理是 legacy 没有的新能力，不属于"对等"，单独列在 V2 独有能力。
- 每完成一个命令：实现 → 测试 → 更新本矩阵 → 提交。
