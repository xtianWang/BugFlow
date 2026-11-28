# BugFlow

面向个人开发者与小型团队的 **Issue 管理后端 + 受控 AI Debug Agent & MCP 服务**。
业务 API、Agent 编排与 MCP 工具共享同一套 FastAPI / SQLAlchemy / JWT 认证、项目级角色权限（Owner / Member / Outsider）与 SQLite 持久化底座，专注于展示可验证的 Python 后端工程与受控 Code Agent 实践。

> **定位与边界说明**：本项目是强调权限隔离、执行安全与可复现评测的受控工程实现，不是无人值守的全自动生产修复平台。模型只能提出调试申请、检索历史或局部修改候选快照，不能自行审批、执行任意 Shell、联网或直接改动原仓库。`main` 分支保留纯净业务 V1 基线（`92370e0`），完整演进能力位于当前分支。

---

## 版本演进与核心能力概览

| 版本 | 核心工程主题 | 关键实现与实测证据 | 详细文档 |
| :--- | :--- | :--- | :--- |
| **V2.6** | **四案例后端缺陷基准与双模型评测** | 覆盖 PATCH 显式 `null`、状态机越级、项目作用域更新、过滤计数与同优先级分页确定性排序 4 个多文件案例；24 次 `runsc` 容器校准拦截全部针对公开测试的特制投机补丁；实测对比 `deepseek-flash` 与 `deepseek-v4-pro` | [四案例基准与实测](docs/benchmark-v2.6.md) |
| **V2.5** | **标准 MCP Server 接入（零外部重依赖）** | 纯 Python 实现 JSON-RPC 2.0 stdio MCP 服务（兼容 `2024-11-05` / `2025-03-26`），逐次校验 `BUGFLOW_MCP_TOKEN` 与可选 `BUGFLOW_MCP_PROJECT_ID` 隔离；暴露 6 个检索与提议工具，刻意排除审批与执行入口 | [MCP 接入与配置](docs/mcp-server.md) |
| **V2.4** | **局部精准编辑、快照代码检索与 Token 预算** | 新增快照内字面量检索 `search_code` 与唯一匹配局部替换 `edit_file`；`ModelRun` 逐请求统计探测与对话 Token 用量，支持 `BUGFLOW_LLM_MAX_TOKENS_BUDGET` 超限熔断与检查点保留 | [精准编辑与预算](docs/v2.4-surgical-and-budget.md) |
| **V2.3** | **项目内相似 Issue 检索与修复历史追溯** | `agent_issue_task_links` 绑定 Issue 与排查任务（防 SQLite ID 复用串号）；中文双字片段 + 英文词 + 领域同义词加权检索，返回可核对的 Issue 与验收报告引用 | [相似检索与历史](docs/issue-history.md) |
| **V2.2** | **PATCH 契约缺陷与防作弊独立验收** | 区分候选公开测试与操作者独立验收测试（模型不可见、不可修改），验证评估器能识别并拒绝“破坏未传字段原值”的错误补丁 | [PATCH 评估记录](docs/eval-patch-null.md) |
| **V2.1** | **Worker 租约恢复与生命周期加固** | `agent_debug_leases` 原子认领、180s 续租与写回 Fencing，防失联/取消后的旧 Worker 覆盖终态；支持 `--recover` 回收与 300s 协作预算 | [V2 可靠性说明](docs/v2-reliability.md) |
| **Agent V1** | **受控 Tool Calling 与 gVisor 沙箱闭环** | 真实 HTTPS Tool Calling、Owner 精确 Commit SHA 审批、Git Worktree 无钩子快照、Linux Docker `runsc` 禁网只读容器执行固定 `pytest` | [Agent V1 架构](docs/agent-v1.md) · [验收记录](docs/验收记录.md) |

---

## 整体架构与安全执行边界

```mermaid
flowchart TD
    User[REST 用户 / JWT] --> API[FastAPI / 项目权限校验]
    IDE[IDE 客户端 / BUGFLOW_MCP_TOKEN] --> MCP[MCP Stdio Server / 项目隔离]
    API --> Business[Project / Member / Issue CRUD]
    API --> ChatAgent[Query Agent Loop / ModelRun 计量]
    ChatAgent <--> LLM[兼容 HTTPS 模型服务]
    ChatAgent --> QueryTools[get_project / get_issue / search_issues / find_related_issues / get_members]
    MCP --> SharedDomain[共享鉴权 + 相似 Issue 检索 + 任务查询]
    QueryTools --> DB[(SQLAlchemy / SQLite)]
    SharedDomain --> DB
    Business --> DB
    ChatAgent --> Pending[待授权 DebugTask: awaiting_authorization]
    MCP --> Pending
    Owner[人类 Owner 独立接口批准精确 Commit SHA] --> Pending
    Pending --> Queue[queued / 原子认领 + 租约 Token Fencing]
    Queue --> Worktree[白名单仓库 / Git 无钩子过滤快照]
    Worktree --> DebugLoop[search_code / read_file / edit_file / replace_file]
    DebugLoop --> Sandbox[Linux Docker + gVisor runsc / 禁网 / 只读挂载 / 固定 pytest]
    Sandbox --> Indep[候选通过后注入操作者独立验收测试]
    Indep --> Report[基线 + 候选测试 + 独立验收 + Token 用量 + 真实 Git Diff]
    Report --> Review[Owner 人工接受或拒绝 / 不自动改写原仓库]
```

核心工程约束：
- **权限与模型解耦**：Prompt 不是安全边界。无论是 `/agent/chat` 还是 MCP `propose_debug_task`，均只能创建 `awaiting_authorization` 提案；审批未暴露为任何模型工具，必须由项目 Owner 通过独立 REST 接口核对精确 `revision` 后放行。
- **版本隔离 ≠ 执行隔离**：Git Worktree（`--no-checkout` + `ls-tree`/`cat-file` 重建受限文本快照并保留可执行位）仅负责版本隔离；测试必须在 Linux Docker + `runsc`（禁网、非 root、只读 rootfs、丢弃全部 Linux Capabilities、限制 CPU/内存/PID/60s 超时）中运行，环境缺失时直接拒绝执行（Fail-closed）。
- **防作弊双层验证**：只有满足“基线公开测试失败（exit 1）+ 真实非空 Diff + 修改后候选测试通过（exit 0）”才标记候选通过；若绑定了操作者独立验收目录（`acceptance_tests`），还必须通过模型不可见的独立测试才标记 `independent_tests_passed`。

---

## 核心业务功能（V1 底座）

- 用户注册、登录、Argon2 密码哈希与 JWT Bearer 身份认证
- Project 创建、查询、部分更新与删除
- Owner / Member / Outsider 三级项目权限控制与跨项目资源隔离
- 项目成员添加、查询与移除（Issue `assignee` 必须为当前项目活跃成员）
- Issue 创建、查询、部分更新、删除、优先级（`low` / `medium` / `high` / `urgent`）与单向状态机：

```text
open -> in_progress -> resolved -> closed
```

| 操作 | Owner | Member | Outsider |
| --- | --- | --- | --- |
| 查看项目、成员、Issue、排查历史与相似检索 | 可以 | 可以 | 不可以 |
| 创建/更新 Issue、推进合法状态、发起 Debug 提议 | 可以 | 可以 | 不可以 |
| 审批 Debug 任务 Commit SHA、取消任务、审核报告 | 可以 | 不可以 | 不可以 |
| 管理项目资料/成员、删除 Project 或 Issue | 可以 | 不可以 | 不可以 |

---

## 项目目录结构

```text
app/
  main.py              # FastAPI 应用入口与路由挂载
  config.py            # 环境变量读取与基础校验
  database.py          # SQLAlchemy Engine、Base 与 Session 依赖
  models.py            # User、Project、ProjectMember、Issue ORM 模型
  schemas.py           # Pydantic 请求与响应契约
  security.py          # Argon2 密码哈希与 JWT 签发/解码
  dependencies.py      # 当前活跃用户鉴权依赖
  permissions.py       # 项目与 Issue 角色权限检查
  routers/             # auth、projects、issues、agent REST 路由
  agent/
    llm.py             # HTTPS 工具调用客户端、能力探测、Token 计量与预算熔断
    service.py         # 查询 Agent Loop、相似检索引用与待审批任务创建
    history.py         # 项目作用域词法 + 领域同义词扩展检索
    mcp_server.py      # 纯 Python JSON-RPC 2.0 Stdio MCP 服务端
    debug.py           # 快照代码检索、唯一匹配局部编辑、受控修复循环与检查点
    worker.py          # 单次任务消费者、权限复核与独立验收编排
    lifecycle.py       # 原子任务认领、租约续期、写回 Fencing 与过期回收
    workspace.py       # 安全无钩子 Git 快照重建与 Diff 提取
    sandbox.py         # Linux Docker + runsc 容器执行与客户端进程可靠回收
    acceptance.py      # 操作者独立验收测试加载、SHA-256 记录与隔离执行
    models.py          # DebugTask、AgentTrace、DebugLease、IssueTaskLink

evaluation/            # 四案例后端修复小型基准（公开源码测试 + 操作者隐藏验收测试）
  cases.py             # 基准案例清单与三态校准锚点（baseline / correct / naive_cheat）
  patch_null/          # FastAPI PATCH 显式 null 清空与省略保留契约
  status_transition/   # 状态机跨阶段跳转拦截与完整前向流转
  tenant_scope/        # 多项目成员作用域下的 Issue 更新与归属隔离
  pagination_tiebreak/ # 条件过滤计数与同优先级 ID 确定性分页

scripts/
  history_demo.py      # 无需 API Key 的相似 Issue 检索演示（支持 --live 真实模型引用）
  mcp_demo.py          # 无需 API Key 的真实子进程 Stdio MCP 交互与权限隔离演示
  live_acceptance.py   # 显式手动触发的 runsc 校准（--calibrate）与真实模型端到端验收
  compare_models.py    # 多案例、多模型受控评测汇总器（正确性、耗时、Token、工具轨迹）
  check_sandbox.py     # 本机 Docker + runsc 安全约束自检
  build_local_sandbox.py # 本地离线受信任沙箱镜像构建脚本

tests/                 # 186 项离线自动化测试（内存 SQLite、MockTransport 与临时 Git 仓库）
docs/                  # 各阶段设计边界、实测数据与面试复盘手册
.github/workflows/     # Windows / Ubuntu × Python 3.12 / 3.14 离线 CI 矩阵
```

---

## 快速开始与本地验证

### 1. 环境准备（推荐 Python 3.12）

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:BUGFLOW_SECRET_KEY = python -c "import secrets; print(secrets.token_hex(32))"
```

Linux：`python3.12 -m venv .venv && source .venv/bin/activate`。
运行离线测试、业务 API、相似 Issue 检索演示及 MCP 演示**均不需要**配置大模型 API Key 或 Docker。

### 2. 运行全量离线测试与无密钥演示

```powershell
# 全量离线测试（使用隔离内存 SQLite，不触碰正式 bugflow.db）
python -B -m pytest -q -p no:cacheprovider

# 演示 1：项目内相似 Issue 检索（中文同义词改写命中）
python -B scripts/history_demo.py

# 演示 2：真实子进程 Stdio MCP 握手、检索、待审批提案与跨项目拦截
python -B scripts/mcp_demo.py
```

截至 2026-11-28（V2.6）：
- **WSL2 Ubuntu（Python 3.12）**：`186 passed`
- **Windows（Python 3.14）**：`184 passed, 2 skipped`（跳过项为 POSIX 可执行位与符号链接平台专属测试）
- GitHub Actions 离线矩阵在 `ubuntu-latest` / `windows-latest` × Python `3.12` / `3.14` 上使用只读权限和公开测试占位环境变量执行同一测试集，不读取任何仓库 Secrets，不调用付费模型。

### 3. 初始化开发数据库并启动 HTTP API

首次使用全新开发库时显式建表（应用启动时不做隐式自动迁移，升级已有库前请先备份）：

```powershell
python -c "from app.database import Base, engine; import app.models; Base.metadata.create_all(engine)"
python -m app.agent.init_db
python -m uvicorn app.main:app --reload
```

启动后访问 `http://127.0.0.1:8000/docs` 查看交互式 OpenAPI 文档。

### 4. 配置模型服务与受控沙箱（可选）

仅在需要运行 `/agent/chat`、Worker 代码修复或真实验收脚本时，在后端与 Worker 进程所在终端配置兼容 Chat Completions Tool Calling 的 HTTPS 模型服务：

```powershell
$env:BUGFLOW_LLM_BASE_URL = 'https://api.deepseek.com'
$env:BUGFLOW_LLM_MODEL = 'deepseek-flash'
$env:BUGFLOW_LLM_THINKING = 'disabled'          # 可选：仅支持留空或 disabled
$env:BUGFLOW_LLM_MAX_TOKENS_BUDGET = '30000'    # 可选：>=100 的十进制整数，为空不限额
$env:BUGFLOW_LLM_API_KEY = Read-Host '输入 API Key' -MaskInput
```

- 密钥仅保存在服务端环境变量，切勿写入代码、命令行参数或前端请求（`.env.example` 仅为说明模板，不会自动加载）。
- 首次带工具调用时，每个 `LLM` 实例会发送一次无业务数据的 `capability_probe` 探测请求（计入 `usage.probe_requests` 与总 Token）。
- 代码排查 Worker、沙箱构建与四案例 `runsc` 基准校准/评测的详细步骤请参阅：
  - [Agent V1 运行与沙箱配置](docs/agent-v1.md)
  - [MCP 客户端接入指南](docs/mcp-server.md)
  - [V2.6 四案例基准校准与双模型实测](docs/benchmark-v2.6.md)
  - [Agent 实习面试复盘手册](docs/面试复盘手册.md)

---

## 当前明确不包含的范围

为保持边界清晰与可审计性，当前版本暂不包含：
- 自动将补丁应用回原仓库、自动 `git commit` / `git push` 或创建 PR
- 任意语言构建工具链、任意 Shell 命令执行或测试文件自动生成/修改
- 跨主机分布式队列（Redis / Kafka）、容器孤儿自动后台守护清理或微服务拆分
- 向量数据库外部索引（当前采用免外部组件的项目内词法 + 领域同义词检索，适用于中小型项目规模）
