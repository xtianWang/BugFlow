# BugFlow V2.5 · 通过 MCP 查询项目和提议调试

从 BugFlow 根目录使用项目虚拟环境执行 `python -B -m app.agent.mcp_server`。客户端通过子进程的标准输入、标准输出交换逐行 UTF-8 JSON；无需启动 HTTP 服务、Worker 或配置模型 API Key。数据库应已按现有部署流程初始化，包含 Issue 与任务关联表。

## 绑定登录身份和项目

用 BugFlow 的 `POST /auth/login` 获取访问令牌，由操作人员把它设置为子进程的 `BUGFLOW_MCP_TOKEN`。同时配置对应部署的 `BUGFLOW_SECRET_KEY` 和 `BUGFLOW_DATABASE_URL`，SQLite 建议使用绝对路径。签名密钥可以签发身份令牌，仅在受信任的服务端主机运行此进程。凭据放入受保护的本机配置，避免写入项目仓库、聊天或日志。

每次工具调用都重新解码 JWT 并用新数据库会话检查用户与项目权限。令牌过期、用户停用或成员关系被撤销后，下次调用即受影响。更新客户端配置中的令牌后，重启子进程。工具参数采用严格类型校验，传入 `user_id`、`token` 或其他未声明字段会返回工具错误。

可选的 `BUGFLOW_MCP_PROJECT_ID` 将所有工具限制在一个项目，包括项目列表和按任务 ID 查询。留空时可访问本人拥有或已加入的项目。非空值须为数据库 ID 范围内的正十进制整数，配置错误时工具调用失败。

## 客户端配置

Antigravity 在 MCP Servers → Manage MCP Servers → View raw config 中编辑配置。Claude Desktop 使用开发者设置中的 `claude_desktop_config.json`，Cursor 可使用个人配置 `~/.cursor/mcp.json`。下面的 Windows 示例显式指定解释器和模块搜索路径，客户端可以从任意目录启动。请替换路径、仓库别名、项目 ID 和凭据占位符。[Antigravity 文档](https://antigravity.google/docs/mcp) · [Claude Desktop 文档](https://modelcontextprotocol.io/docs/develop/connect-local-servers) · [Cursor 文档](https://cursor.com/docs/context/mcp)

```json
{
  "mcpServers": {
    "bugflow": {
      "command": "D:/Projects/BugFlow/.venv/Scripts/python.exe",
      "args": ["-B", "-m", "app.agent.mcp_server"],
      "env": {
        "PYTHONPATH": "D:/Projects/BugFlow",
        "BUGFLOW_DATABASE_URL": "sqlite:///D:/BugFlowData/review.db",
        "BUGFLOW_SECRET_KEY": "<部署签名密钥>",
        "BUGFLOW_MCP_TOKEN": "<登录令牌>",
        "BUGFLOW_MCP_PROJECT_ID": "7",
        "BUGFLOW_AGENT_REPOSITORIES": "{\"backend\":{\"project_id\":7,\"path\":\"D:/Repos/backend\"}}"
      }
    }
  }
}
```

Codex 的原生配置文件为 `~/.codex/config.toml`。预先在启动 Codex 的环境中设置下列变量，通过 `env_vars` 将它们传给 BugFlow。Linux 上替换为本机虚拟环境的 `bin/python` 和项目绝对路径。[OpenAI 官方 MCP 配置](https://developers.openai.com/codex/mcp/)

```toml
[mcp_servers.bugflow]
command = "D:/Projects/BugFlow/.venv/Scripts/python.exe"
args = ["-B", "-m", "app.agent.mcp_server"]
cwd = "D:/Projects/BugFlow"
env_vars = ["BUGFLOW_DATABASE_URL", "BUGFLOW_SECRET_KEY", "BUGFLOW_MCP_TOKEN", "BUGFLOW_MCP_PROJECT_ID", "BUGFLOW_AGENT_REPOSITORIES"]
```

## 六个工具

| 工具 | 参数 | 返回值及权限检查 |
| --- | --- | --- |
| `list_projects` | 空对象 | 可访问项目的 ID、名称、描述及本人角色 owner / member |
| `get_issue` | project_id、issue_id | 项目内 Issue 的标题、描述、状态、优先级及负责人 |
| `find_related_issues` | project_id、query，可选 exclude_issue_id | 复用本地词项与同义词检索，返回匹配词、报告摘要和独立验收状态 |
| `get_issue_debug_history` | project_id、issue_id，可选 offset | 按时间倒序返回最多 50 个任务；校验 Issue 创建时间，防止 ID 重用时串入旧记录 |
| `get_debug_task` | task_id | 按任务所属项目鉴权，返回版本、状态、人工决定及已记录的完整报告，包括验证、独立验收、用量、差异和摘要 |
| `propose_debug_task` | project_id、repository、reason，可选 issue_id | 校验项目权限、Issue 归属及操作人员预设的仓库别名，读取 HEAD SHA，原子写入待审批任务和可选关联 |

提议成功返回 `task_id`、`revision` 和 `awaiting_authorization`。人类 Owner 核对具体 SHA 后，通过 REST 的 `POST /agent/tasks/{task_id}/approve` 显式提交 `{"authorize_code_execution":true,"revision":"<核对过的 SHA>"}`，成功后任务才进入队列。MCP 工具清单刻意排除了批准、取消、评审和 Worker 执行入口，成员或 Owner 身份的客户端都只能提议。

## 协议与离线复现

客户端先发送 `initialize`，服务端协商 2024-11-05 或 2025-03-26，其他版本回退到前者。客户端确认支持协商结果后发送 `notifications/initialized`。通知没有响应行；`ping` 返回空对象。`tools/list` 返回输入 JSON Schema，`tools/call` 的业务结果编码在 `content[0].text` 中。JSON 解析失败、无效请求、未知方法及无效调用参数分别返回 -32700、-32600、-32601、-32602。已知工具的字段校验失败、权限拒绝和仓库错误则返回 `result.isError=true`。

```shell
python -B scripts/mcp_demo.py
python -B -m pytest tests/test_mcp_server.py -q
```

演示脚本创建临时 SQLite 数据库和 Git 仓库，通过真实注册、登录接口取得 Member 身份，再通过标准输入输出检索相似 Issue 并提议任务。脚本从 REST 核对已保存任务的状态及 SHA，并验证同一成员读取未加入项目的 Issue 会被拒绝。
