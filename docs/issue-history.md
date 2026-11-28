# 项目内相似 Issue 与修复历史

升级前备份数据库，在项目环境设置 BUGFLOW_SECRET_KEY 与目标 BUGFLOW_DATABASE_URL 后，显式运行 `python -m app.agent.init_db`。该命令幂等新增 agent_issue_task_links；旧任务保持未关联，查询不会根据标题猜测历史归属。

1. 登录并取得项目访问权限，创建当前 Issue。
2. POST /agent/chat 提供当前 project_id、issue_id、message，例如“我的备注不能置空，之前有类似问题吗？”。issue_id 可省略；提供时由服务端验证归属。当前 Issue 被排除出相似结果。
3. Agent 可调用 find_related_issues。响应中的 sources 来自实际工具命中，附相对 API 路径、摘要、匹配词和报告状态；读取这些路径同样需要有效 Bearer 身份。模型生成的正文与原始证据可分别核对。
4. 在同一 Issue 上提出 Debug 请求，任务与关联记录一起提交。Owner 仍须批准具体 SHA。审批、测试、独立验收与人工决定分别记录。
5. GET /agent/projects/{project_id}/issues/{issue_id}/debug-history 列出最近的任务，offset 翻页，每页50条。点击相对 task URL 可用相同身份读取完整报告。

直接检索：GET /agent/projects/{project_id}/related-issues?q=备注置空，可附 issue_id 排除当前记录。返回最多5项，每项最多带2个相关任务摘要。数据库按项目过滤 Issue 和任务，关联还校验 Issue 创建时间，避免 SQLite ID 重用导致旧报告串到新 Issue。

### 检索选择

这是轻量检索增强生成。英文词与中文双字片段提取后，用一个小型领域词表补充同义概念。匹配标题、描述、报告摘要分别按 3、2、1 加权，总分相同时按 Issue ID 排序。报告参与匹配，独立验证与人工接受保持独立字段。无命中时检索返回空列表，提示模型说明证据不足。摘要和用户输入均为不可信内容。

离线对照使用“备注置空 / 描述清空”“登陆失效 / 登录过期”“duplicate / 重复申请”“名额 / 容量不足”四组人工样例及无关干扰项。关闭同义扩展的词法检索为 0/4，开启后首位命中 4/4。词表针对这些领域概念，此结果只检验预设行为；通用语义召回和 embedding 模型质量尚未测量。当前方案免外部索引与索引同步，代价是请求时扫描项目记录，适用于小项目。报告中的模型摘要仍需结合验证字段和原始测试阅读。

### 复现

在仓库根目录、安装依赖的环境运行：

```sh
python -B scripts/history_demo.py
python -B -m pytest tests/test_issue_history.py -q
```

脚本使用内存数据库注册临时用户，创建两条 Issue，经真实 HTTP 路由检索。加 --live 会使用配置的 LLM，请求历史引用并验证返回源 ID；这会产生服务商费用。具备 runsc 环境时，`scripts/live_acceptance.py --patch-null` 另行验证批准、修复、独立验收、审核后按 Issue 找回同一任务的完整链路。

2026-11-28 本地验收：真实 DeepSeek 查询引用 Issue #1，指出历史项缺乏复现步骤和已验证根因。另一次 DeepSeek + WSL2/runsc 修复运行耗时 39.34 秒，任务 succeeded，独立验收通过，Owner 接受后历史接口和成员检索均返回该任务，原临时仓库内容保持完整。两次均使用一次性业务数据。
