# Supervisor Agent

> 智能 Agent 监督引擎 — 派发任务、监控执行、安全审查、诊断自愈。

Supervisor 是一个 **Agent 编排层**，它不直接干活，而是管理其他 AI Agent（Claude Code、Codex、OpenCode 等），像一个智能管家：

- 接到任务 → 自动匹配最合适的工具
- 工具出错 → 自己诊断修复，搞不定再升级
- 敏感操作 → 拦截并等你批准
- 所有操作 → 完整记录，随时回溯

## 架构

```
你给任务 → Supervisor Core ──→ Dispatcher (能力匹配)
                    │                  │
                    │           ┌──────┴──────┐
                    │           ▼             ▼
                    │     Claude Code    Codex/OpenCode
                    │           │             │
                    │           └──────┬──────┘
                    │                  ▼
                    │          Security Gate
                    │         ├─ 安全 → 放行
                    │         └─ 敏感 → 等你批准
                    │                  │
                    │                  ▼
                    │           ┌──────────┐
                    │           │ 落地文件  │
                    │           └──────────┘
                    │
                    └── Diagnosis Engine (出错自愈)
                         L1 重试 → L2 调参 → L3 改提示
                         → L4 升级工具 → L5 求助用户
```

## 快速开始

### 安装

```bash
git clone <repo>
cd supervisor

# Python 3.11+
# 基础运行
pip install .

# 或完整安装（Web UI + 测试 + 通知 + 远程 Worker + PostgreSQL）
pip install ".[web,test,notify,remote,postgres]"
```

### 运行一个任务

```bash
# V2 执行路径（推荐）
python -m cli.main v2 run "写一个 Python 端口扫描器"
python -m cli.main --v2 run "写一个 Python 端口扫描器"   # 旧写法（仍可用）

# Legacy 执行路径（维护模式，默认兼容）
python -m cli.main run "写一个 Python 端口扫描器"
python -m cli.main --legacy run "写一个 Python 端口扫描器"
```

> **执行路径说明**
> - **V2（推荐）**：包含状态机、执行前安全审批（R0-R4）、验证器、Agent 路由、项目记忆等完整能力。
>   - 主用法：`v2 <command>`（如 `v2 batch`、`v2 history`）
>   - `--v2 run` 为兼容旧写法的别名
> - **Legacy（维护模式）**：不再增加新功能，仅修严重 Bug。
>   - `--legacy` / 默认走 legacy
> - `--v2` 与 `--legacy` 不能同时指定。
> - Legacy 入口会向 stderr 打印一次温和提示（不污染 stdout / 自动化输出）。
>
> ⚠️ **未来计划**：V2 稳定后将切换为默认执行路径，Legacy 冻结。见「默认路径切换说明」。

### 批量执行

```bash
python -m cli.main v2 batch "任务1" "任务2" "任务3" -P 3
```

### 启动 Web UI

```bash
python -m cli.main serve
# 访问 http://127.0.0.1:8080
```

### 启动 TUI 仪表盘

```bash
python -m cli.main dashboard
```

## CLI 命令参考

### Legacy（维护模式）

| 命令 | 功能 |
|------|------|
| `run <prompt>` | 运行单个任务 |
| `batch <prompts...>` | 批量执行多个任务 |
| `status` | 查看系统状态 |
| `show <task_id>` | 查看任务详情 |
| `list` | 列出所有任务 |
| `cancel <task_id>` | 取消运行中的任务 |
| `retry <task_id>` | 重试失败任务 |
| `history` | 查看历史任务 |
| `schedule ...` | 定时任务（add/list/remove/toggle） |
| `workflow ...` | DAG 工作流（run/validate） |
| `dispatch <prompt>` | 查看调度匹配情况 |
| `check` | 检查环境配置 |
| `dashboard` | TUI 实时仪表盘 |
| `serve` | 启动 Web UI |

### V2（推荐）— `v2 <command>`

| 命令 | 功能 |
|------|------|
| `v2 run <goal>` | 运行目标（状态机 + 安全审批 + 验证） |
| `v2 batch <goals...> -P N` | 并行批量执行 |
| `v2 status` | V2 系统状态（含 Worker） |
| `v2 show <task_id>` | 查看任务详情 |
| `v2 history [--status] [--query]` | 历史查询 |
| `v2 cancel <task_id>` | 取消任务 |
| `v2 retry <task_id>` | 重试任务 |
| `v2 accept / reject <task_id>` | 验收 / 拒绝（READY_FOR_REVIEW） |
| `v2 approvals` | 查看审批队列 |
| `v2 schedule ...` | V2 定时任务 |
| `v2 workflow run <file>` | V2 DAG 工作流 |
| `v2 dispatch <goal>` | Agent 匹配排名 |
| `v2 check` | V2 环境自检 |
| `v2 serve` | V2 Web 仪表盘 |
| `v2 workers / worker-start / worker-stop` | Worker 管理 |
| `v2 remember / recall / memory-stats` | 项目长期记忆 |
| `v2 plugin list / info` | 插件管理 |

### 选项

```bash
# 指定工具
python -m cli.main run "写代码" --agent codex

# 批量任务并行度
python -m cli.main v2 batch "A" "B" "C" -P 2

# 历史筛选
python -m cli.main v2 history --limit 50 --status failed
python -m cli.main v2 history --query "端口扫描"
```

## 配置

编辑 `config.yaml`：

### 工具配置

```yaml
tools:
  claude_code:
    enabled: true
    command: "claude"
    args: ["-p"]
    capabilities: ["coding", "debug", "review", "security", "general"]
    priority: 1          # 数值越小优先级越高
    timeout: 300

  codex:
    enabled: true
    command: "codex"
    args: ["exec"]
    capabilities: ["coding", "review"]
    priority: 2

  opencode:
    enabled: true
    command: "opencode"
    args: ["run"]
    capabilities: ["coding", "general"]
    priority: 3
```

### 安全规则

安全规则分两级：

- **`block`** — 必须用户审批才能执行
- **`warn`** — 记录警告但自动放行

```yaml
security:
  rules:
    - pattern: "sudo\\s+"
      action: "block"
      description: "sudo 提权操作"
    - pattern: "pip\\s+install"
      action: "warn"
      description: "安装 Python 包"

  allowed_paths:
    - "C:/Users/k/projects"
```

### 调度器专业度权重

调度器内置了各工具的专业度评分，用于智能匹配任务：

| 工具 | 编码 | 调试 | 审查 | 安全 | 通用 |
|------|------|------|------|------|------|
| Claude Code | 1.0 | 0.9 | 0.8 | 0.9 | 1.0 |
| Codex | 0.8 | 0.7 | 1.0 | — | 0.6 |
| OpenCode | 0.7 | — | — | — | 0.9 |

## 项目结构

```
supervisor/
├── core/                  # 核心逻辑
│   ├── supervisor.py      #   主循环
│   ├── task.py            #   任务状态机
│   ├── security.py        #   安全门禁
│   ├── diagnosis.py       #   诊断自愈引擎
│   └── repository.py      #   SQLite 持久化
├── adapters/              # 工具适配器
│   ├── base.py            #   抽象基类
│   ├── claude_code.py     #   Claude Code
│   ├── codex.py           #   Codex
│   ├── opencode.py        #   OpenCode
│   ├── workbuddy.py       #   WorkBuddy
│   └── registry.py        #   适配器注册中心
├── scheduler/             # 调度器
│   ├── dispatcher.py      #   能力匹配调度
│   ├── parallel.py        #   并行执行控制
│   └── monitor.py         #   进度监控
├── cli/                   # 命令行界面
│   ├── main.py            #   CLI 入口
│   └── dashboard.py       #   TUI 仪表盘
├── web/                   # Web UI
│   ├── app.py             #   FastAPI 应用
│   └── templates/         #   Jinja2 模板
├── config/                # 配置
│   ├── settings.py        #   配置加载
│   └── config.yaml        #   配置文件
├── utils/                 # 工具
│   └── logging.py         #   审计日志
└── pyproject.toml         # 依赖声明（pip install .）
```

## 调度策略

### 能力检测

Supervisor 从任务描述中自动检测所需能力：

| 关键词 | 检测能力 |
|--------|----------|
| 写/实现/创建/coding/generate | `coding` |
| 调试/修复/bug/debug/error | `debug` |
| 审查/review/审计/inspect | `review` |
| 安全/security/漏洞/vulnerability | `security` |
| 兜底 | `general` |

### 评分公式

```
score = 专业度分 - 负载罚分 + 优先级加分
```

- **专业度分**: 各工具在检测到的能力上的权重之和
- **负载罚分**: 正在运行的任务数 × 0.3
- **优先级加分**: (100 - priority) × 0.05

## 诊断自愈级别

| 级别 | 策略 | 适用场景 |
|------|------|----------|
| L1 | 直接重试 | 超时、网络波动 |
| L2 | 调整参数 | 增加超时、添加延迟 |
| L3 | 修改提示 | 缩短上下文、重新组织 |
| L4 | 升级工具 | 当前工具不可用、切换模型 |
| L5 | 求助用户 | 权限问题、持续失败 |

## 开发

```bash
# 安装全部依赖（含测试）
pip install ".[web,test,notify,remote,postgres]"

# 运行测试
python -m pytest tests/
```

## 默认路径切换说明

> **生效版本：** 本版本（0.2.0）V2 为推荐路径，但**默认仍走 Legacy**。
> 下一版本起将评估切换 V2 为默认执行路径。

### 当前状态

- `supervisor run` → **Legacy**（保持兼容，避免现有脚本行为变化）
- `supervisor v2 run` / `--v2 run` → **V2**（推荐）
- `supervisor --legacy run` → 显式 Legacy（为将来切默认做准备）

### 切换 V2 为默认前的门槛

1. **CI 全绿**：Windows + Ubuntu × Python 3.11/3.12，含安装 OpenSSL 的远程 Worker 测试链
   - ✅ Windows 3.11/3.12 + cancel×20 全绿（含 .cmd shim 回归测试）
   - ⏳ Ubuntu 被 GitHub 托管 runner 反复在安装阶段回收（基础设施问题，已加 `retry-on`，待 infra 恢复后验证）
2. **Windows 取消测试**：连续运行 20 次无挂起 ✅
3. **V2 真实 Agent 冒烟**：硬超时 + 可靠清理 ✅
4. **功能对等**：Legacy 常用命令在 V2 中达到功能对等 ✅（见 [LEGACY-V2-PARITY.md](LEGACY-V2-PARITY.md)）
5. **提前一版发布说明**：本说明即门槛 5 交付 ✅

### 切换后行为（未来版本）

- `supervisor run` → V2
- `supervisor --legacy run` → 显式进入维护中的 Legacy
- Legacy 冻结，仅修严重 Bug

### 迁移影响

- 现有脚本如果使用 `supervisor run ...` 且依赖 legacy 行为，切换前请显式改为 `supervisor --legacy run ...`
- V2 数据与 Legacy 完全隔离（`~/.supervisor/v2/` vs 原目录），互不影响

## 许可证

MIT