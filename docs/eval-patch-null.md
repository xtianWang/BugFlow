# PATCH 显式 null 受控评估

2026-11-26，在 BugFlow 86eab8e 上测试人工构造的 FastAPI + SQLite 案例。Issue 约定显式 null 清空描述，省略字段保留原值。测试通过 HTTP PATCH 调用接口并用独立连接读取持久化结果。

WSL2 Ubuntu，runsc，镜像 sha256:203571383ae6a02c6bf08d1fcdf02dc5003db0977d712f91799a4e41367975d1。临时仓库首次运行的基线提交为 2e0cbabf959ded56b009858c753c45ed1ca1f9e1。公开测试位于 evaluation/patch_null/source，额外验收文件位于 operator，不进入临时源仓库。

| 手工版本 | 公开测试退出码 | 加入操作者测试后的退出码 | 观察 |
|---|---:|---:|---|
| exclude_none=True | 1 | 1 | 显式 null 后仍返回 keep me |
| exclude_unset=True | 0 | 0 | 两个契约均通过 |
| 每次强制设置 description=None | 0 | 1 | 改名后意外清空描述 |

从仓库根目录在具备 Docker/runsc 访问权限的 Linux 终端运行，使用已安装项目依赖的 Python：

```sh
export BUGFLOW_SANDBOX_IMAGE=sha256:203571383ae6a02c6bf08d1fcdf02dc5003db0977d712f91799a4e41367975d1
python -B scripts/live_acceptance.py --calibrate
```

每行 JSON 包含该版本的 Git diff、两轮 pytest 输出、耗时、验收文件哈希与基线 SHA。三组共执行六次沙箱测试。

真实 Agent 首次尝试停在 chat，错误为 llm_not_configured。没有模型工具轨迹、模型补丁或 token 用量。配置运行进程的 BUGFLOW_LLM_API_KEY、BUGFLOW_LLM_MODEL 和对应 BUGFLOW_LLM_BASE_URL 后执行：

```sh
python -B scripts/live_acceptance.py --patch-null
```

该入口复用一次性项目和内存数据库。模型提议后，脚本通过独立 Owner HTTP 请求批准指定版本，再由 Worker 执行。检查任务报告中的 trace、diff、baseline、tests 和 independent_validation。脚本默认使用 DeepSeek 的 disabled thinking 配置。

### 配置完成后的首次真实模型运行

2026-11-26，deepseek-flash 在上述基线与镜像上完成修复。从发起 chat 到取得任务结果耗时 30.76 秒。基线公开测试 1 failed，候选公开测试 1 passed，加入操作者用例后 2 passed，状态 independent_tests_passed。原始临时仓库保持干净。

Debug 工具轨迹为 list_files → read_file × 3 → replace_file → run_tests。实际补丁将 exclude_none=True 改为 exclude_unset=True，并增加 name/description 可写字段列表。显式 null 清空描述、仅改名保留描述两项行为均通过 HTTP 响应和 SQLite 读回验证。

补丁审阅发现 app/projects.py、conftest.py、test_clear.py 同时出现 100755 → 100644 权限位变化，后两个文件内容未变。此项属于无关 Diff。脚本未采集 token 用量或账单金额。

### V2.2 双模型比较

在具有 runsc 权限的 Linux 终端中配置同一 DeepSeek 服务的模型密钥、基础地址和上述固定镜像，执行：

```sh
python -B scripts/compare_models.py deepseek-flash deepseek-v4-pro
```

每个模型启动全新的验收进程、内存业务库和临时 Git 仓库。每个模型执行一次，最多四个不同模型，真实运行会产生提供商费用。计时包括启动、Git 操作、HTTP 请求、沙箱与清理。多个模型独立使用同一个服务地址和密钥。输出保留失败行，只在基线 SHA、镜像 ID 和验收测试哈希一致时标记 same_fixture。通过条件同时检查基线失败、候选通过、独立验收通过、非空 Diff 和原仓库完整性。退出码 0 表示整组通过。CI 只运行离线测试。

初次案例发现的权限位噪音已在工作区创建逻辑中修复，Linux 回归用例验证编辑前 Diff 为空，编辑后只含预期内容变化。

2026-11-28 实测，same_fixture=true。两次原仓库完整性检查通过。每个模型各一次：

| 模型 | 公开基线 / 候选 / 联合验收退出码 | Debug 工具调用 | 端到端时间 |
|---|---|---:|---:|
| deepseek-flash | 1 / 0 / 0 | 7 | 42.82 秒 |
| deepseek-v4-pro | 1 / 0 / 0 | 6 | 51.29 秒 |

两个模型均列出文件、读取源码、替换文件、执行测试，分别读取了四次和三次文件。样本仅涉及一个契约缺陷和一次顺序运行，耗时包含网络和沙箱开销。token 用量、费用和跨任务成功率未测量。
