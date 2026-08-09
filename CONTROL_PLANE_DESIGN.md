# Control Plane 设计（V2 升级为系统的分水岭）

**日期：** 2026-08-08  
**前置条件：** 门槛 2/3/4/5 完成；门槛 1 Windows 全绿（Ubuntu 待 infra 恢复）  
**目的：** 把 V2 从"CLI 工具"升级为"常驻控制平面 + 多客户端"的系统形态，解决跨进程 cancel、常驻调度、跨会话审批。

---

## 1. 总体形态

```
┌─────────────────────────────────────────────┐
│              Control Plane (daemon)         │
│  ┌──────────┐ ┌──────────┐ ┌────────────┐  │
│  │ Runtime   │ │ Scheduler │ │ Approval   │  │
│  │ (执行)    │ │ (常驻tick)│ │ (跨会话)   │  │
│  └──────────┘ └──────────┘ └────────────┘  │
│  ┌──────────┐ ┌──────────┐ ┌────────────┐  │
│  │ 租约管理  │ │ 状态机   │ │ SQLite     │  │
│  │ fencing  │ │          │ │ (单写者)   │  │
│  └──────────┘ └──────────┘ └────────────┘  │
└───────────────┬─────────────────────────────┘
                │ 本地 IPC (Unix socket / Windows named pipe)
    ┌───────────┼───────────┬───────────────┐
    ▼           ▼           ▼               ▼
  CLI run    CLI cancel  CLI approvals   Web UI
  CLI batch  CLI status  CLI schedule
```

- **Control Plane 是唯一持有 Runtime 的进程**（单写者）。
- **CLI/Web 是瘦客户端**：通过 IPC 发命令、收状态，不直接碰 `_running` 字典。
- 跨进程 cancel 的本质：CLI → daemon 的 `cancel` 请求 → daemon 内部终止真实进程。

---

## 2. 单实例 daemon 生命周期与 PID/锁文件

### 2.1 单实例保证

用 PID 锁文件 + 进程存活探测 + **唯一 daemon token** 保证单实例：

```
锁文件: ~/.supervisor/v2/control.lock
内容: {
  "pid": 12345,
  "token": "6f9b...",        # 唯一 daemon token（每次启动随机生成）
  "started_at": "2026-08-08T...",  # 进程启动时间
  "port": 8090
}
```

**获取锁逻辑（防 PID 重用）：**
1. 读 `control.lock`。
2. 若存在：用 **PID + 启动时间** 双重校验存活。
   - POSIX：`/proc/<pid>/stat` 的 `starttime` 与 `started_at` 比对（PID 重用会改变 starttime）。
   - Windows：`OpenProcess` + 查询进程创建时间，与 `started_at` 比对。
   - 简化版：用 daemon token 文件 + `os.kill(pid, 0)`；仅当 token 文件和 PID 都匹配才认为存活。
3. 存活 → 返回 "already running"（附带当前 token/port，CLI 连它）。
4. 不存活（崩溃残留）→ 覆盖锁文件，成为新 daemon（新 token）。
5. 用 `fcntl.flock`（POSIX）或 `msvcrt.locking`（Windows）做原子性保护。

**token 的用途：**
- IPC 客户端连接时需携带 token（见 §3.4 认证），防同机其他进程冒用。
- daemon 重启后 token 变化 → 旧 IPC 客户端失效需重连。

### 2.2 生命周期

| 事件 | 行为 |
|------|------|
| `v2 daemon start` | 获取锁 → 启动 Runtime + Scheduler tick → 写锁文件 → 前台或后台运行 |
| `v2 daemon stop` | 优雅停止：停 scheduler → 停正在运行的 attempts（发 cancel）→ 释放锁 |
| 崩溃 | 锁文件残留但 PID 消失 → 下次 `start` 检测到后接管 |
| 手动 kill | PID 消失 → 锁被接管；SQLite WAL 保证状态不丢 |

### 2.3 启动参数

```
v2 daemon start [--port 8090] [--schedule-interval 15] [--foreground]
v2 daemon stop
v2 daemon status    # 是否在运行、uptime、端口、锁文件路径
```

---

## 3. CLI ↔ daemon 的本地 IPC 协议

### 3.1 传输选择

| 平台 | 传输 | 理由 |
|------|------|------|
| Windows | **Named Pipe** (`\\.\pipe\supervisor-v2`) | Windows 原生 IPC，无端口冲突 |
| POSIX | **Unix domain socket** (`~/.supervisor/v2/control.sock`) | 本地最快，无网络暴露 |
| 备选 | localhost TCP | 跨平台统一，但需防端口占用 |

**第一版**：统一用 localhost TCP（跨平台最简单，复用现有 asyncio 代码），绑定 `127.0.0.1` 不对外暴露。Named pipe / unix socket 作为 v2 优化。

### 3.2 消息协议（JSON over length-prefixed 或 newline-delimited）

```
请求:  {"id": "req-1", "method": "auth", "params": {"token": "6f9b..."}}   # 连接建立后首条
请求:  {"id": "req-2", "method": "task.cancel", "params": {"task_id": "abc"}}
响应:  {"id": "req-2", "ok": true, "result": {...}}
事件:  {"type": "task.updated", "data": {"task_id": "abc", "status": "cancelled"}}
```

### 3.3 方法清单

| 方法 | 方向 | 说明 |
|------|------|------|
| `auth` | CLI→daemon | **认证**（token 校验，连接后首条必须） |
| `ping` | CLI→daemon | 探活 |
| `task.submit` | CLI→daemon | 提交任务，返回 task_id |
| `task.status` | CLI→daemon | 查询任务状态 |
| `task.list` | CLI→daemon | 列出任务 |
| `task.cancel` | CLI→daemon | **跨进程取消**（daemon 内部终止进程） |
| `task.retry` | CLI→daemon | 重试任务 |
| `task.accept/reject` | CLI→daemon | 验收/拒绝 |
| `approval.list` | CLI→daemon | 列出待审批 |
| `approval.resolve` | CLI→daemon | 审批决定（approve/reject） |
| `schedule.list` | CLI→daemon | 定时任务列表 |
| `worker.status` | CLI→daemon | Worker 状态 |
| `event.subscribe` | CLI→daemon | 订阅实时事件流 |

### 3.4 IPC 认证（绑定 127.0.0.1 不够）

绑定 `127.0.0.1` 只限制网络范围，**同机其他进程仍可连接**调用 `cancel`/`approve`。必须加认证：

- **token 认证**：daemon 启动生成 `token`（写入锁文件，见 §2.1）。每个 IPC 连接建立时，客户端必须发送 `auth` 消息携带 token；daemon 校验，失败即断开。
- token 从 `~/.supervisor/v2/control.lock` 读取（权限设为仅当前用户可读）。
- 简化版（第一版）：token 校验 + 仅监听 127.0.0.1。生产可升级为 Windows named pipe / unix socket（内核级访问控制，无需自实现认证）。

### 3.5 CLI 无 daemon 时的行为

- `v2 run` 等命令：若 daemon 未运行 → 自动尝试 `v2 daemon start`（或提示并退出）。
- **决定**：第一版 CLI 自动拉起 daemon（`v2 run` 隐式保证 daemon 在跑），避免用户手动两步。

---

## 4. SQLite 并发语义（单写者模型）

### 4.1 原则

Control Plane 是 **唯一写者**，SQLite 无需处理多写者竞争。

| 数据 | 表 | 写者 |
|------|-----|------|
| 任务状态 | `v2_tasks` | daemon |
| 步骤/尝试 | `v2_steps`, `v2_attempts` | daemon |
| 事件 | `v2_events` | daemon |
| 租约 | `v2_leases` | daemon |
| 审批 | `v2_approvals` | daemon（CLI 经 IPC 请求写） |

### 4.2 租约 + fencing token 的并发语义

- **租约记录**：`step_id, attempt_id, lease_id, generation, expires_at, status`
- **唯一约束**：`UNIQUE(step_id, attempt_id)`，防止同一尝试被两次领取。
- **领取**：`UPDATE v2_leases SET status='active', worker_id=?, lease_id=?, generation=generation+1 WHERE step_id=? AND (status='released' OR expires_at < now)` —— 原子条件更新，行锁保证。
- **fencing token**：`generation` 每次 Plan 切换/重试递增。Worker 持有旧 generation 的租约 → daemon 拒绝其上报的事件（`WHERE generation = ?` 校验）。
- **幂等**：`attempt_id` 是主键，重复 `INSERT ... ON CONFLICT DO NOTHING` 防重放。

### 4.3 崩溃恢复

- SQLite `PRAGMA journal_mode=WAL`（多读单写，读不阻塞写）。
- daemon 启动时扫描 `v2_attempts`：状态 `running` 但无有效租约 → 标记 `failed`（原因 `LEASE_EXPIRED` 或 `CONTROL_PLANE_RESTART`）。
- `busy_timeout` 避免连接竞争。

---

## 5. 跨进程 cancel 的信号传递与确认

### 5.1 流程

```
CLI: v2 cancel <task_id>
  → IPC task.cancel {task_id}
  → daemon 找到该任务的运行中 attempt
  → daemon 调用 ProcessWrapper/Executor 终止进程树
  → 状态机: RUNNING → CANCELLED
  → daemon 返回 {ok: true, confirmed: true}
  → 推送 task.updated 事件
```

### 5.2 确认语义

- **cancel 必须确认进程已死**：terminate → `proc.wait(timeout=5)` → 确认 returncode 非 None。
- 若 5s 未死 → 强杀 → 再确认。
- 确认成功后状态才置 `CANCELLED`，避免"状态改了进程还活着"。

### 5.3 幂等

- 重复 cancel 同任务 → 第二次返回 `{ok: true, already_cancelled: true}`。
- cancel 已完成任务 → 返回 `{ok: false, reason: "task not running"}`。

---

## 6. Scheduler 常驻 tick、崩溃恢复、幂等

### 6.1 常驻 tick

- daemon 内 `V2Scheduler` 循环，`check_interval`（默认 15s）。
- 每个 tick：扫 `v2_schedules` 表 → 到期的 → 提交任务 → 更新 `last_run`。

### 6.2 崩溃恢复与重复触发幂等

- **Outbox / dispatch intent**（关键）：不能只"先推进 next_run 再提交"——两步之间崩溃会丢任务。
  - 每个到期调度先写一条 `dispatch_intent`（状态 `pending`）：`schedule_id, scheduled_run, goal, created_at`。
  - 从 `dispatch_intent` 提交任务成功后，把 intent 标为 `dispatched`。
  - daemon 重启时：扫 `pending` 的 intent → 未提交的补提交（at-least-once），已 `dispatched` 的不重复。
- **防重复**：`(schedule_id, scheduled_run)` 在 `dispatch_intent` 表唯一，防同一次调度被两次执行。
- **恢复**：daemon 重启后从 SQLite 恢复 schedule + intent 状态，无需从内存重建。

### 6.3 时间来源

- 用本地时钟；重启后按 `next_run` 计算，不依赖 uptime。

---

## 7. 审批请求跨 CLI 会话

### 7.1 问题

现在审批处理器是 CLI 进程内的交互函数（`_cli_approval_handler`），daemon 跑任务时无法弹到用户终端。

### 7.2 方案

```
任务遇到 R3/R4
  → daemon 创建 ApprovalRequest，状态 pending，落库
  → 推送 approval.requested 事件
  → 用户在任何终端: v2 approvals       # 列出待审批
  → 用户: v2 approve <req_id>          # IPC approval.resolve
  → daemon 校验 grant 范围 → 恢复执行
```

### 7.3 两种审批模式

| 模式 | 说明 | 触发 |
|------|------|------|
| **交互**（`v2 run --interactive`） | CLI 阻塞等用户终端内审批 | 用户想当场决定 |
| **异步**（默认） | daemon 挂起，用户另开终端审批 | 用户想边看边批 |

- 默认异步：`v2 run` 提交后返回，任务挂起等待审批，用户用 `v2 approvals` / `v2 approve` 处理。
- `--interactive` 保留旧行为（终端内 prompt）。

### 7.4 授权签发

- 审批通过 → daemon 签发范围授权（复用 `SecurityEnforcer`），绑定 task/attempt/scope/有效期。
- 授权落库，跨会话可查。

---

## 8. 目录结构变更

```
supervisor/
├── control/
│   ├── __init__.py
│   ├── daemon.py          # 单实例生命周期 + PID 锁
│   ├── server.py          # IPC 服务器（asyncio TCP）
│   ├── client.py          # IPC 客户端（CLI 用）
│   ├── protocol.py        # 消息协议 + 方法分发
│   └── recovery.py        # 崩溃恢复（租约扫描、running 清理）
├── cli/
│   ├── v2.py              # 现有 v2 命令（改为走 IPC client）
│   └── daemon.py          # v2 daemon start/stop/status
├── core/v2/
│   └── ...                # 复用现有（Runtime/Scheduler/SecurityEnforcer）
└── tests/v2/
    ├── test_daemon.py     # 单实例、锁、生命周期
    ├── test_ipc.py        # 协议、方法、跨进程 cancel
    ├── test_recovery.py   # 崩溃恢复、租约清理
    └── test_approval_async.py  # 跨会话审批
```

---

## 9. 实施顺序（垂直切片）

1. **daemon 生命周期切片**：PID 锁 + `v2 daemon start/stop/status` + 单实例测试
2. **IPC 协议切片**：protocol + server + client + `ping` + 跨进程 `task.submit/status`
3. **跨进程 cancel 切片**：`task.cancel` → 真实终止 → 确认 → 测试
4. **Scheduler 常驻切片**：daemon 内 tick + 幂等触发 + 崩溃恢复
5. **异步审批切片**：approval 落库 + `v2 approvals/approve` 跨会话
6. **CLI 迁移切片**：现有 `v2 run/batch/...` 改走 IPC client，daemon 自动拉起

每个切片：实现 + 测试 + 提交。

---

## 10. 验收标准

- `v2 daemon start` 后，另一个终端 `v2 cancel` 能真实终止运行中任务（跨进程确认）。
- `v2 schedule add` 后，daemon 常驻 tick 能触发任务，daemon 崩溃重启不重复触发。
- `v2 run` 遇危险操作 → 另一终端 `v2 approvals` 可见、`v2 approve` 可恢复。
- daemon 单实例：重复 start 返回 already running。
- 全部原有 446 tests 仍通过（CLI 改走 IPC 后 legacy 不受影响）。
