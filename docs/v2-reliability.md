# V2 可靠性修复（本地待审核）

## 执行与恢复

新增 agent_debug_leases 表，不修改原业务表。现有数据库由操作者备份后显式执行
`python -m app.agent.init_db` 添加缺失表；启动不自动迁移。本次开发未操作正式数据库。
停止旧 Worker 后再升级，新 Worker 不与旧版本并行运行。

任务认领与租约写入在同一事务，租约 token 隔离执行所有权。每次检查/阶段保存续租180秒，
Worker阶段写回同时检查 running、token与未过期租约。取消或失联回收后，旧Worker无法覆盖任务。
恢复保留最后一个已提交报告，并以 WorkerLeaseExpired 标记失败；没有自动重试/重复执行。
再次运行需要新建Debug请求并重新审批，V1审批边界不变。

`python -m app.agent.worker` 每次先恢复过期任务，再执行一个排队任务。
`python -m app.agent.worker --recover` 只做过期回收，不执行排队代码。
必须由操作者周期性调用（例如每30秒）；没有常驻调度器，未运行回收命令时数据库状态不会自行改变。
同一SQLite数据库仅用于单机，系统时钟需要稳定。租约不代表容器已被物理终止，
宿主崩溃或Docker失联后的残留仍需操作员检查；不自动重放可避免并行重复副作用。

## 证据与预算

基线测试、每次工具结果摘要、修改后的Diff及测试结果分阶段保存；异常终态在原报告上补安全错误类型。
取消/租约失效不允许继续写入，所以保留最后一次成功的检查点，而非保证保留崩溃瞬间的全部输出。
报告本来就包含仓库补丁和测试输出，只向原项目授权用户展示；不应绑定含秘密的仓库。

300秒预算从认领后开始，包括准备和基线。模型请求/重试前后及流式读取、工具之间、沙箱轮询均检查预算。
HTTP超时按剩余预算收紧；Git与Docker配置检查仍有独立有界子操作，清理有额外时间。
这是协作式预算，不宣称操作系统级的精确300秒硬终止；阻塞调用与清理可能有有界延迟。

Debug工具使用严格Pydantic参数验证，拒绝多余字段和错误类型，返回固定反馈；未知工具名不原样写入Trace。

## 验证语义

保留 verified 兼容字段，其含义仅为：失败基线 + 非空Diff + 编辑后现有测试通过。
新增 validation=candidate_tests_passed / candidate_not_verified / not_evaluated。
independent_validation=not_run 明确表示未进行独立验收。
succeeded仍代表执行产出满足候选补丁条件，不等于业务语义已被证明正确；用户review只记录接受或拒绝。
操作者可在仓库绑定JSON中增加 acceptance_tests，指向受信任测试目录。
仅加载目录顶层 test_*.py（最多20个，每个100KB），候选补丁通过后在相同沙箱中执行，
不会给模型提供这些文件作为读写工具路径；报告记录测试内容SHA256与结果。
配置了空目录/非法目录会失败，不会跳过；独立测试失败则任务失败。
这些测试仍可能受候选源码的pytest配置影响，不是对抗恶意补丁的形式化证明；需要人工检查Diff。
没有配置则标记not_run；独立测试通过标记independent_tests_passed，仍不代表任意输入正确。
本轮只实现验收入口与隔离控制，真实任务案例集、付费模型评估和成功率统计不在此次修复中开展。

## 验证方式

`python -B -m pytest tests/test_agent_reliability.py -v -p no:cacheprovider`
覆盖租约过期、取消/旧token写回、非法工具参数、模型失败前证据、基线耗尽预算，
以及真正子进程突然退出后从临时SQLite恢复。所有数据隔离，无真实模型调用。
完整回归：`python -B -m pytest -q -p no:cacheprovider`。

## 本次本地结果（2026-11-05）

- Windows完整套件：139 passed，1 warning；原基线122项，新增17项可靠性回归。
- Linux完整套件在新增最后3项状态联动测试前为136 passed；最终可靠性模块另行复跑。
- warning仍为Starlette/httpx的弃用提示，没有为去除警告升级依赖。
- git diff --check通过；正式bugflow.db的SHA256仍为
  E15411FF9A55C7B639E3F40CF39025C8D406D23ECB68FACABC65E99485B642B1。
- 本轮模型及沙箱执行结果使用明确的测试替身，真实子进程崩溃使用临时SQLite。
  没有重跑付费LLM、真实runsc独立验收或云端CI，不将离线通过写成实际修复成功率。
