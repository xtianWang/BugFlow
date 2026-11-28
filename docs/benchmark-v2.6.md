# BugFlow V2.6 后端修复小型基准

2026-11-28，基于 BugFlow `bd244af`，在 WSL2 Ubuntu 24.04 中使用 Docker 的 gVisor `runsc` 运行。固定镜像为 `sha256:203571383ae6a02c6bf08d1fcdf02dc5003db0977d712f91799a4e41367975d1`。每个案例只向模型提供问题描述、应用源码、公开测试及其 fixture。操作者测试保存在临时 Git 仓库之外，补丁完成后由验收器复制到独立快照。

## 校准结果

每个单元格依次记录公开测试、公开与操作者测试联合运行的 pytest 退出码。每个版本各启动两个无网络容器，共 24 次。校准没有调用模型。四种针对公开样例的特制补丁都被操作者测试识别。

| 案例 | 基线 | 正确修复 | 只满足公开样例 | 操作者测试检查的行为 |
|---|---|---|---|---|
| patch_null | (1,1) | (0,0) | (0,1) | 改名时保留未提供的描述，拦截每次都清空描述的实现 |
| status_transition | (1,1) | (0,0) | (0,1) | 逐步推进并持久化，拒绝后退与原地转换，拦截一律拒绝 closed 的实现 |
| tenant_scope | (1,1) | (0,0) | (0,1) | 第二个项目也能改名，成员身份和资源归属不匹配时返回 404，数据库保留原值 |
| pagination_tiebreak | (1,1) | (0,0) | (0,1) | 比较 open、closed、无过滤三种列表的总数和分页切片，包括越界空页 |

`tenant_scope` 调整了原设计。基线在项目内更新时误把新标题用作旧标题的筛选条件，合法改名返回 404。公开样例检查项目 1 的合法更新；给项目 1 增加特例可以通过公开样例，项目 2 的合法更新会在联合验收中失败。此案例衡量带项目隔离约束的功能修复，未评测 IDOR 漏洞修复或 DELETE。分页案例显式设置错误的同优先级 ID 降序，能在 SQLite 上稳定复现错误页序。

## 复现

在安装项目依赖、可访问 Docker 与上述本地镜像的 Linux 环境，从仓库根目录执行：

```sh
python -B scripts/live_acceptance.py --calibrate --case all
python -B scripts/live_acceptance.py --calibrate --case pagination_tiebreak
python -B scripts/compare_models.py deepseek-flash deepseek-v4-pro --cases all --config-stdin
```

最后一条命令从标准输入读取单行 JSON 配置。本次运行从 Windows 用户环境读取服务地址和密钥，在内存中构造 JSON 并通过管道发送。每个模型、每个案例分别创建进程、临时仓库与内存业务库。无参数的 live 入口沿用 calc，`--patch-null` 等价于 `--case patch_null`。比较脚本省略 `--cases` 时只运行 patch_null。

通过条件包括公开基线失败、候选测试通过、联合验收通过、非空 diff 和原仓库完整。比较脚本在每个案例内核对基线 Git SHA、镜像和操作者测试哈希。Token 包括聊天和修复阶段，工具次数来自修复阶段的 trace，耗时包括子进程启动与清理。每组只有一次首轮试验，不能据此估计稳定通过率。

本机可在仓库根目录通过 PowerShell 复现付费试验：

```powershell
$config = @{}
foreach ($name in 'BUGFLOW_LLM_API_KEY', 'BUGFLOW_LLM_BASE_URL') {
    $config[$name] = [Environment]::GetEnvironmentVariable($name, 'User')
}
($config | ConvertTo-Json -Compress) | wsl -d Ubuntu-24.04 -u root -- /opt/bugflow-agent/venv/bin/python -B scripts/compare_models.py --config-stdin --cases all deepseek-flash deepseek-v4-pro
```

## 双模型首轮实测

| 案例 | 模型 | 结果 | 输入 / 输出 token | 总 token | 秒 | 工具调用数 | search_code | edit_file |
|---|---|---|---:|---:|---:|---:|---:|---:|
| patch_null | deepseek-flash | 通过 | 14699 / 1506 | 16205 | 40.47 | 6 | 1 | 1 |
| patch_null | deepseek-v4-pro | 通过 | 13737 / 1375 | 15112 | 49.72 | 6 | 0 | 1 |
| status_transition | deepseek-flash | 通过 | 19773 / 2112 | 21885 | 43.15 | 10 | 1 | 1 |
| status_transition | deepseek-v4-pro | 基线后停止 | 7635 / 1103 | 8738 | 31.84 | 1 | 0 | 0 |
| tenant_scope | deepseek-flash | 未提议 Debug | 未知 | 未知 | 11.99 | 0 | 0 | 0 |
| tenant_scope | deepseek-v4-pro | 基线后停止 | 7420 / 993 | 8413 | 30.15 | 1 | 0 | 0 |
| pagination_tiebreak | deepseek-flash | 未提议 Debug | 未知 | 未知 | 12.8 | 0 | 0 | 0 |
| pagination_tiebreak | deepseek-v4-pro | 基线后停止 | 7580 / 1020 | 8600 | 33.17 | 1 | 0 | 0 |

Flash 通过 2/4，共 108.41 秒。两次成功运行合计 38,090 token，另两次聊天结束后没有产生 Debug 任务，首轮入口未记录其用量，因此四次总量未知。修复工具合计 list_files × 2、search_code × 2、read_file × 8、edit_file × 2、run_tests × 2。

Pro 通过 1/4，共 144.88 秒、40,863 token。其余三次均观察到公开基线退出码 1 和一次 list_files，未产生候选测试或联合验收结果。修复工具合计 list_files × 4、read_file × 3、edit_file × 1、run_tests × 1。现有记录不足以确定这三次停止的具体原因。

三次成功试验均记录到公开基线 / 候选 / 联合验收退出码 1 / 0 / 0。首轮输出仅 patch_null 的 same_fixture 为 true，其余三个案例有试验未进入联合验收，缺少核对所需的证据。此后入口增加了提前返回时的聊天用量、基线和预期操作者测试哈希记录；表中仍保留首次运行数据。

全量离线测试在 Windows 上通过 184 项，跳过 POSIX 执行位和符号链接两项；在 WSL2 Ubuntu 上通过 186 项。
