# BugFlow V3.1 · 从模糊 Issue 到补丁审查

## Issue 澄清与源码定位

项目成员可调用 `POST /agent/projects/{project_id}/issues/{issue_id}/triage`。请求示例：

```json
{"repository":"backend","use_llm":false,"post_questions_as_comment":true}
```

只有一个仓库绑定时可省略别名。接口固定当前 HEAD，汇总 Issue、最近 20 条讨论、同项目相关 Issue 与正负修复经验。默认使用本地词法与符号检索，禁用远程 embedding。AST 读取过滤快照中的 Python 源码，提取字面量路由、函数签名、直接继承 BaseModel 的字段、声明式表结构和项目内导入。关键词命中和导入关系共同决定最多八个候选模块的排序。动态导入、运行期注册和间接继承可能遗漏；排名反映调查优先级。

返回的 `contract` 包含现象、待验证的机制、修复目标和回归约束。缺少复现条件、期望结果或检测到相互矛盾的表述时，`clarity` 为 `needs_clarification`。可选写回会发布带 `[Triage Clarification]` 前缀的问题，相同问题顺序重试时复用已有评论。补充输入和期望后可再次编译。设置 `use_llm=true` 时最多发送一次无工具的模型请求，只细化机制假设；失败时保留静态结果与错误码。响应含使用量。

## 授权修复

Owner 批准具体 revision 后，worker 在该 revision 的独立快照内重新编译，记录 `report.bug_spec`，将候选文件、导入边、主要符号和契约交给 Debug Agent。关联 Issue 的最近五条讨论进入 worker 上下文。pytest 的精简错误摘要用于模型交互，报告保留 sandbox 返回的原始输出。工具 `revert_file({"path":"app/example.py"})` 恢复当前任务首次编辑前的字节。撤销后重新计算 diff，先前的测试通过记录不能验证新的工作区状态。

## 审查、版本漂移与导出

项目成员调用 `GET /agent/tasks/{task_id}/lineage`，可见任务基线、检查时的 HEAD、是否漂移、改动文件与原始 UTF-8 diff 的 SHA-256。服务在临时过滤快照上执行 `git apply --check`。结果仅针对响应中的 `current_head`，后续 HEAD 变动需要重新检查。

| drift_status | 含义 |
| --- | --- |
| up_to_date | 基线等于 HEAD，补丁可应用 |
| drifted_clean | HEAD 已前进，补丁仍可应用 |
| conflict | 补丁无法在该 HEAD 的许可文件上通过检查 |
| empty_patch | 没有可检查的 diff |

`GET /agent/tasks/{task_id}/patch` 为成功且未被拒绝的任务返回 JSON。将 `patch` 字段按 UTF-8 原样保存为返回的 `filename` 即可导出。文件头列出主题、基线、diff 哈希和独立验收状态。可应用性描述文本能否合并，业务行为仍需在新版本上验证。MCP 的 `triage_issue` 和 `check_task_lineage` 复用项目权限，并遵守配置的项目范围。

## WSL2 Ubuntu 24.04 / runsc 实测

使用 `deepseek-flash`、临时仓库和内存数据库。镜像为 `sha256:203571383ae6a02c6bf08d1fcdf02dc5003db0977d712f91799a4e41367975d1`。Windows 用户环境中的连接配置通过 `--config-stdin` 管道传入。每轮从新的项目开始，未预置历史修复经验，因此不能据此衡量记忆召回的增益。

| 用例与入口 | 结果 | 输入 / 输出 tokens | 合计 | 时间 |
| --- | --- | ---: | ---: | ---: |
| pagination_tiebreak，原始聊天入口 | 模型未提议 Debug | 4910 / 760 | 5670 | 14.46 秒 |
| pagination_tiebreak，模糊报告加澄清评论 | 修复成功，独立验收通过，原仓库完整 | 21331 / 2525 | 23856 | 44.39 秒 |
| status_transition，首次 | 基线 1，候选 1→0，独立验收 0 | 26477 / 1830 | 28307 | 51.51 秒 |
| status_transition，压缩上下文后 | 基线 1，候选 0，独立验收 0 | 21619 / 2190 | 23809 | 44.71 秒 |

两次状态流转试验都产出 12 行 diff，检查确认原仓库完整。V2.6 同模型该用例使用 21885 tokens；本轮分别增加 6422 和 1924。压缩后的试验仍调用一次 list_files 和六次 read_file。V2.6 分页用例同样未提议 Debug，历史 token 数未知。以上数据无法证明总体节省 token 或提高通过率。

分页澄清轮从 `needs_clarification` 变为 `ready`，前两名依次为 `app/queries.py`、`app/api.py`，编译使用 0 tokens。聊天与修复共 11 次模型请求，本轮未召回历史记忆。此轮增加了评论及契约提示，与原始聊天试验的输入不同。

双平台全量回归：Windows 200 项通过、2 项跳过；WSL2 Ubuntu 24.04 全部 202 项通过。

离线回归入口为 `python -m pytest tests/test_spec_lineage_v31.py`。原始聊天试验使用 `scripts/compare_models.py deepseek-flash --cases pagination_tiebreak --config-stdin`。模糊报告试验使用 `scripts/live_acceptance.py --case pagination_tiebreak --ambiguous-issue --config-stdin`，配置中指定模型。该模式先记录澄清问题，再由成员评论补充基准公开描述，将生成的契约交给聊天入口。
