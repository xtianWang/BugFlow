# BugFlow

面向个人开发者与小型团队的 **Issue 管理后端 + 专精缺陷工程生命周期的受控 AI Debug Agent & MCP 平台**。
业务 API、混合 RAG 记忆检索、模糊 Issue 规格编译器、受控沙箱执行与 MCP 工具服务共享同一套 FastAPI / SQLAlchemy / JWT 认证、项目级角色权限（Owner / Member / Outsider）与 SQLite 持久化底座。

> **核心差异化定位（对比通用 CLI 编码助手）**：通用编码 Agent（如 Codex / Cursor）擅长单人会话内的代码修改，但缺乏团队级历史记忆、模糊 Issue 工程化消歧与服务端补丁治理。BugFlow 专注于 **“理解需求（AST 静态预定位 + 澄清追问）→ 制度化修复（正负经验记忆 + gVisor 沙箱 + 独立防作弊验收）→ 版本谱系管理（HEAD 漂移冲突检测 + 标准 `.patch` 导出）”** 的完整工程闭环。

---

## 版本演进与核心能力全景（V1 → V3.2）

| 版本 | 核心工程主题 | 关键实现与实测证据 | 详细文档 |
| :--- | :--- | :--- | :--- |
| **V3.2** | **零依赖双模式工程控制台（`/ui`）与一键演示环境** | 原生 JavaScript（defer 加载） + CSS 变量构建暗/亮双主题 `/ui` 控制台（零 `node_modules` / 零 CDN），支持 **Team 协作模式**（Issue 筛选、评论、0-Token Triage 澄清、Hybrid RAG + 正负向 RepairMemory 卡片、Owner SHA 绑定审批、Lineage 漂移徽章、Unified Diff 与 `.patch` 下载）与 **Personal 极简 Debug 模式** 一键切换；提供 `scripts/demo_seed.py` 一键生成隔离演示库与多模块 Git 仓库 | [控制台入口](app/static/index.html) · [一键演示脚本](scripts/demo_seed.py) |
| **V3.1** | **模糊 Issue 规格编译、0-Token AST 预定位与补丁谱系治理** | Python `ast` 零 Token 提取路由/Schema/表结构与跨模块导入链，检测模糊报告并可按请求写入 `[Triage Clarification]` 澄清评论；新增 `revert_file` 回滚与 pytest 报错摘要裁剪；基于临时快照 `git apply --check` 检测 `up_to_date` / `drifted_clean` / `conflict` 漂移状态并导出 `.patch`；此前未通过的 `pagination_tiebreak` 经澄清编译后通过真实 `runsc` 独立验收 | [规格编译与谱系](docs/spec-lineage-v3.1.md) |
| **V3.0** | **三通道混合 RAG 与正负双轨修复记忆库** | 字段加权 Okapi BM25 + 技术符号/路径/异常签名通道 + 可选 HTTPS `/embeddings` 语义向量 RRF 融合；自动沉淀正向验证修复卡与负向反模式警示卡（含独立验收失败与 Owner 拒绝附言）；16 查询消融基准 `MRR` 从 `0.071`（纯词法）/ `0.286`（V2.3）提升至 `1.000`，平均延时 `3.92 ms`，跨项目泄露率 `0%` | [混合 RAG 与记忆](docs/rag-memory-v3.0.md) |
| **V2.7** | **轻量高性能后端加固、并发安全与存储压缩** | 文件级 SQLite 自动启用 `WAL`、`foreign_keys=ON`、`busy_timeout=5000`；Issue 列表复合索引过滤、确定性分页与 `X-Total-Count`；单条 SQL 原子条件状态流转与 `expected_updated_at` 乐观锁（多线程并发实测 `1×200 + 3×409`）；移除成员同事务解绑未关闭 Issue；新增 `IssueComment` 及保留审计字段的 `prune --vacuum` 日志压缩工具 | [后端加固与效率账本](docs/backend-v2.7-hardening.md) |
| **V2.6** | **四案例后端缺陷基准与双模型评测** | 覆盖 PATCH 显式 `null`、状态机越级、项目作用域更新、过滤计数与同优先级分页 4 个多文件案例；24 次 `runsc` 容器三态校准 100% 拦截投机补丁 | [四案例基准与实测](docs/benchmark-v2.6.md) |
| **V2.5** | **标准 MCP Server 接入（零外部重依赖）** | 纯 Python 实现 JSON-RPC 2.0 Stdio MCP 服务（现已扩展至 9 个受控工具，含 `triage_issue`、`search_repair_memory`、`check_task_lineage`），逐次复核 JWT 与项目作用域，物理隔离审批与执行入口 | [MCP 接入与配置](docs/mcp-server.md) |
| **V2.4** | **局部精准编辑、快照检索与 Token 预算** | 新增 `search_code` 与唯一匹配局部替换 `edit_file`；`ModelRun` 逐请求统计探测与对话 Token，支持 `BUGFLOW_LLM_MAX_TOKENS_BUDGET` 超限熔断 | [精准编辑与预算](docs/v2.4-surgical-and-budget.md) |
| **V2.1–V2.3** | **租约 Fencing、防作弊独立验收与相似检索** | `agent_debug_leases` 180s 续租与写回 Fencing；分离候选公开测试与操作者隐藏验收测试；`agent_issue_task_links` 关联修复历史 | [V2 可靠性](docs/v2-reliability.md) · [相似检索](docs/issue-history.md) |
| **Agent V1** | **受控 Tool Calling 与 gVisor 沙箱闭环** | 真实 HTTPS Tool Calling、Owner 精确 Commit SHA 审批、无钩子 Git 快照、Linux Docker `runsc` 禁网只读容器执行固定 `pytest` | [Agent V1 架构](docs/agent-v1.md) · [验收记录](docs/验收记录.md) |

---

## 可视化工程控制台（`/ui` · Team / Personal 双模式）

无需安装 Node.js 或任何前端构建依赖，启动 FastAPI 后访问 `http://127.0.0.1:8000/ui/` 即可使用；运行一键演示脚本可在 `tmp/` 下生成包含 4 条典型 Issue、正负向 RepairMemory 与完整 Unified Diff 的隔离演示环境（不触碰正式 `bugflow.db`）：

```powershell
# 1. 一键生成隔离演示库（tmp/demo_bugflow.db）与多模块 Git 仓库（tmp/demo_repo），并打印启动命令
python scripts/demo_seed.py
# 2. 按脚本输出的 PowerShell 命令启动 uvicorn 后，访问 http://127.0.0.1:8000/ui/
#    内置 Demo 快捷填入：Owner (owner@bugflow.dev) / Dev (dev@bugflow.dev)，密码 demo123456
```

- **Team 协作模式**：三栏工程工作台，覆盖 Issue 筛选与评论、0-Token AST Triage 澄清追问、Hybrid RAG 相似历史、正/负向 RepairMemory 经验库、Owner SHA 绑定审批、双验收与 Token 计量、`up_to_date` 谱系检测及高亮 Unified Diff / `.patch` 导出。

![BugFlow Team 协作模式](docs/assets/ui-team-mode.png)

- **Personal 极简 Debug 模式**：双栏个人排错视图，隐藏团队协作卡片，聚焦快速录入报错并一键 Triage、AST 调用链预定位、反模式警示条与一键发起/批准 Debug。

![BugFlow Personal 极简 Debug 模式](docs/assets/ui-personal-mode.png)

---

## 整体架构与安全执行边界

```mermaid
flowchart TD
    User[REST 用户 / JWT] --> API[FastAPI / WAL 并发安全 / 角色鉴权]
    IDE[IDE 客户端 / BUGFLOW_MCP_TOKEN] --> MCP[9-Tool Stdio MCP Server / 项目隔离]
    API --> Business[Project / Member / Issue 分页过滤 / IssueComment]
    API --> Triage[0-Token AST 预定位 + 模糊度检测 BugSpec]
    Triage -->|needs_clarification| Business
    API --> ChatAgent[Query Agent Loop / ModelRun 计量]
    ChatAgent <--> HybridRAG[3-Channel Hybrid RAG: BM25 + Symbol + Embedding RRF]
    MCP --> HybridRAG
    HybridRAG <--> DB[(SQLAlchemy / SQLite WAL + RepairMemory)]
    Business --> DB
    ChatAgent --> Pending[待授权 DebugTask: awaiting_authorization]
    MCP --> Pending
    Owner[人类 Owner 独立接口核对精确 Commit SHA 批准] --> Pending
    Pending --> Queue[queued / 原子认领 + 180s 租约 Fencing]
    Queue --> Worktree[无钩子过滤快照 + AST BugSpec + 正负经验记忆注入]
    Worktree --> DebugLoop[search_code / read_file / edit_file / revert_file]
    DebugLoop --> Sandbox[Linux Docker + gVisor runsc / 禁网只读 / 失败摘要提取]
    Sandbox --> Indep[注入仓库外操作者隐藏验收测试]
    Indep --> Memory[自动沉淀正向验证卡 / 负向反模式警示卡]
    Memory --> Lineage[HEAD 漂移 git apply --check 校验 / 标准 .patch 导出]
```

### 轻量级与资源效率约束（Anti-Bloat Design）
- **零重型依赖膨胀**：`requirements.txt` 始终仅保留 **8 个基础 Python 包**（无 PyTorch、无重型向量数据库、无黑盒 Agent 框架）。
- **Token 经济学**：仓库 AST 路由/Schema/导入链预定位、`BugSpec` 模糊度判定、BM25+符号混合检索全部支持 **0 LLM Token 本地确定性运行**；注入 Worker 的 `BugSpec`（`<= 1800` 字符）、`RepairMemory`（`<= 1600` 字符）与 pytest 失败摘要（`<= 4000` 字符）均设硬性截断上界。
- **磁盘与内存自洁**：Issue 与评论列表强制分页上界（`limit <= 100`）；快照与漂移检查均在 `TemporaryDirectory` + `finally` 中强制回收；提供 `python -m app.agent.prune --days 30 --vacuum` 在保留审计元数据的前提下裁剪陈旧测试输出并回收 SQLite 物理页。

---

## 快速开始与本地验证

### 1. 环境准备（推荐 Python 3.12）

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:BUGFLOW_SECRET_KEY = python -c "import secrets; print(secrets.token_hex(32))"
```

### 2. 运行全量离线测试与无密钥基准/演示

运行以下全部测试与评测脚本**均无需配置大模型 API Key 或 Docker**：

```powershell
# 全量离线测试（隔离内存/临时 SQLite，不触碰正式 bugflow.db）
python -B -m pytest -q -p no:cacheprovider

python -B evaluation/bench_concurrency.py

# 16 查询三模式检索消融基准（Lexical vs V2.3 vs V3.0 Hybrid RAG）
python -B scripts/eval_retrieval.py

# 真实子进程 Stdio MCP 握手、检索、待审批提案与跨项目拦截演示
python -B scripts/mcp_demo.py

# 相似 Issue 与历史引用演示
python -B scripts/history_demo.py
```

本轮 Windows 实测见 [可复现基准报告](docs/BENCHMARK_REPORT.md)。以下为 V3.2 平台记录：
- **WSL2 Ubuntu 24.04（Python 3.12）**：**`212 passed`**
- **Windows（Python 3.14）**：**`210 passed, 2 skipped`**（跳过项为 POSIX 可执行位与符号链接平台专属测试）

### 3. 初始化数据库、启动服务与存储维护

```powershell
# 显式初始化基础表与增量 Agent/评论/记忆表及复合索引（幂等可重入）
python -c "from app.database import Base, engine; import app.models; Base.metadata.create_all(engine)"
python -m app.agent.init_db

# 启动 FastAPI 服务（访问 http://127.0.0.1:8000/docs 查看完整 OpenAPI 文档）
python -m uvicorn app.main:app --reload

# 可选：预览或执行 30 天前终态任务日志压缩与 SQLite 空间回收
python -m app.agent.prune --days 30 --dry-run
python -m app.agent.prune --days 30 --vacuum
```

### 4. 模型服务与受控沙箱配置（可选）

无需供应商密钥即可验证聊天请求与缓存：在 BugFlow 目录运行 `python scripts/verify_gateway_integration.py`。环境准备、手动启动和 Compose 命令见 [MiniLLM-Gateway 联调指南](docs/GATEWAY_INTEGRATION.md)。

仅在调用 `/agent/chat`、`use_llm=true` 规格细化、远程 `/embeddings` 或运行 `runsc` 沙箱修复时配置：

```powershell
$env:BUGFLOW_LLM_BASE_URL = 'https://api.deepseek.com'
$env:BUGFLOW_LLM_MODEL = 'deepseek-flash'
$env:BUGFLOW_LLM_THINKING = 'disabled'
$env:BUGFLOW_LLM_MAX_TOKENS_BUDGET = '30000'
$env:BUGFLOW_EMBEDDING_MODEL = ''               # 留空则仅运行本地 BM25+符号双通道检索
$env:BUGFLOW_LLM_API_KEY = Read-Host '输入 API Key' -MaskInput
```

进一步阅读：
- [V3.1 模糊 Issue 规格编译、AST 预定位与补丁谱系治理](docs/spec-lineage-v3.1.md)
- [V3.0 混合 RAG 架构、正负修复记忆与 16 查询消融实验](docs/rag-memory-v3.0.md)
- [V2.7 后端 SQLite WAL 并发加固与存储效率账本](docs/backend-v2.7-hardening.md)
- [V2.6 四案例后端修复基准与双模型实测](docs/benchmark-v2.6.md)
- [V2.5 MCP 客户端配置说明](docs/mcp-server.md)
- [Agent 实习面试复盘手册（V3.2 完整版）](docs/面试复盘手册.md)
