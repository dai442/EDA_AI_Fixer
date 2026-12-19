# 架构、事务与边界

> 主入口见 [README](../README.md)。

## 项目目标

原理图完成后，DRC/ERC 问题排查和重复修改成本较高。项目通过以下闭环降低修复风险：

```text
检测问题
  -> 风险分级
  -> 结构化计划
  -> 人工审批（仅电气问题）
  -> 官方 API 执行
  -> 原生 DRC / 属性回读
  -> 哈希比较
  -> 失败恢复
```

大模型只输出带目标和动作的结构化计划，不直接编辑 `.eprj3`、`.esch2` 或画布数据。

---

## 安全策略

| 等级 | 当前处理 |
| --- | --- |
| Auto | 重复/未分配位号等可证明唯一的机械问题 |
| Confirm | 悬空引脚、悬空导线、缺失或无法推断的元件属性 |
| Suggest | 缺失去耦电容、孤立器件 |
| Refuse | 强电/弱电安全间距不足、未知问题、动作不在白名单或无法证明唯一安全结果 |

默认流程只检测和规划。执行电气修改必须先生成审批记录，再由 `safe_run`
调用唯一写入执行器 `apply_plan`。AI 只能提出结构化建议，不能决定执行或
直接修改工程。

---

## 工业适用边界与规则成熟度

EDA Fixer 当前定位是“确定性工程筛查与安全修复门禁”，不是默认具备认证资格的制造签核平台。

| 等级 | 定义 | 当前允许的门禁语义 |
| --- | --- | --- |
| L3 认证规则 | 具有明确标准、版本、适用范围、假阴性验证和责任主体 | 可作为正式制造签核门禁，允许使用“禁止打样” |
| L2 工程筛查 | 有确定性实现和测试，但未完成认证 | 可阻断自动修复和自动放行，需人工或认证工具复核，不得表述为认证结论 |
| L1 启发式建议 | DFM、去耦距离、孤立器件等建议 | 仅作建议，不单独阻断发布 |

当前 `HIGH_LOW_VOLTAGE_CLEARANCE` 属于 L2 工程筛查：二维铜边间距不等于认证级 clearance/creepage。默认界面使用“2D 工程筛查 · 禁止自动放行 · 非认证签核”；只有经过完整性验证和独立评审的 L3 认证规则包才允许显示“禁止打样”。

详见 [INDUSTRIAL_BOUNDARIES.md](INDUSTRIAL_BOUNDARIES.md)。

---

## 后台检测任务与异步进度

Studio 检测通过持久化后台任务运行。

- 任务保存在 `<runsRoot>/.jobs/` 的 SQLite 中；状态为 `queued`、`running`、`succeeded`、`failed`、`cancelled`。
- 阶段为 `queued`、`starting`、`detecting-pcb`、`merging`、`completed`。
- worker 启动前获取工程共享锁，运行 `detect_all.py --stream-progress`，持续写心跳，并回收遗留的 `running` 检测任务。
- Studio 将 `jobId` 保存到 `sessionStorage`，刷新后继续查询真实进度。

### API

- `POST /api/detect/jobs`：提交 `project`、`schematic`、`page`、`skipDrc`，返回 `jobId` 和 `workerPid`。
- `GET /api/detect/jobs?jobId=<jobId>`：查询持久化任务、事件和结果。
- `POST /api/detect/jobs/cancel`：按 `jobId` 发起协作式取消。

写接口沿用 CSRF 校验。取消时 worker 终止检测进程组，宽限期后强制结束。

### 验证

运行 `python3 scripts/verify_detect_job.py --project /path/to/board.eprj3 --timeout 900`。
脚本检查有序阶段、进度单调性和持久化结果，成功时输出 `SMOKE DETECT JOB OK`。相关契约测试已纳入 `ctest`。

### 边界

- 异步队列只用于只读检测；真实写入仍必须同步走 `plan -> approve -> safe_run -> apply_plan`。
- 当前面向本机单工程；任务记录和 `worker.log` 尚未自动轮转或清理。

---

## 跨进程工程锁

同一工程的 CLI、Web 和后台 worker 可能同时运行。项目通过本机文件锁避免并发写入互相覆盖。

- Python 实现在 `scripts/project_lock.py`，C++ 实现在 `src/project_lock.hpp`。
- 锁身份由规范化工程路径的 FNV-1a 64 位摘要生成；`.eprj3` 索引文件归一为其父目录，因此文件路径和目录路径映射同一把锁。
- 默认锁目录为 `eda-fixer-locks-<uid>`；可用 `EDA_FIXER_LOCK_ROOT` 覆盖。
- 父进程已持锁时设置 `EDA_FIXER_PROJECT_LOCK_HELD=1`，子工具跳过重复加锁；普通调用不要手动设置。
- 覆盖范围：
  - Web 项目操作先获取服务内串行锁，再按操作类型获取项目共享/独占锁；
  - `safe_run` 在整个事务期间持有独占锁；
  - 独立 `apply_plan`、`snapshot restore`、`fix --rollback` 持有独占锁；
  - `snapshot create/compare` 使用共享锁；
  - 后台检测 worker 运行 `detect_all.py` 时持有共享锁。
- `runId` 作用域的 Web 请求会从 run-state 解析工程路径；无法解析时退化为按 run ID 的锁作用域。
- 该锁用于本机进程间互斥，不是分布式锁；外部编辑器绕过锁修改工程时，后续回滚仍由工程指纹检查拦截。

---

## 当前限制

- 重复位号自动改名已在真实工程副本验证；未分配位号可被检测并在可推断位号前缀时尝试规划，但真实工程评测中仍可能被规划器安全拦截。
- 去耦缺失和孤立器件已实现网表级检测，但仍是启发式建议，不能自动增删器件。
- 电气动作执行器支持 `connect_pin`、`set_no_connect`、`set_property`（当前仅 `Value`）、`rename_designator` 和定向 `remove_dangling_wire`；其它动作只作为人工建议。
- `run/resume` 已实现持久化轮次、自动连续动作和 3 轮上限；复杂的人工审批仍需逐轮恢复。
- Function Calling 目前仅完成 DeepSeek 实测，不声明其它厂商兼容。
- 原理图快照示例含有 `COMPANION_MISSING` 格式警告，不影响当前验证，但需在最终测试工程中修正。
- Web 控制台已提供审批、执行、报告、回滚、多模型对比和指标面板；指标目前以文本/JSON 展示，尚无图形化趋势看板。

- Windows 桌面入口目前依赖 Edge/Chrome `--app` 模式，不是签名的独立 `.exe` 安装包。
- 历史真实回放依赖本机已有成功任务数据库，不能在未运行过检测的机器或空 `runs/.jobs` 上凭空生成数据。
- 学术封面是项目内原创概念示意，不代表具体工程实测值。
- 跨进程工程锁是本机文件锁，不是分布式锁；外部编辑器绕过锁修改工程时，回滚阶段仍由工程指纹检查拦截。
- 如果只在 WSL 设置 `EDA_WEB_TOKEN`，Windows 桌面启动器还需要在 Windows 环境读取同名变量，或先完成带 token 的 Cookie 初始化。

---

## 下一阶段

1. 为真实 EDA 多轮会话补充更细的取消与失败诊断；确定性子进程已有可配置超时，`safe_run` 已覆盖中断回滚。
2. 增加更复杂的多轮运行、网表拒绝和中断恢复自动化测试。
3. 完成未分配位号的真实工程自动分配与修复验证。
4. 为去耦和孤立器件增加更多正反例测试与置信度评估。
5. 扩展自动强电/弱电基准板，增加网格覆铜、`pcb_PrimitiveFill` 和规则回显的真实 EDA 回归，并补齐特殊焊盘分层外形和认证级爬电/电气间隙评估。
6. 为 Web 运行指标增加图形化趋势看板。
7. 增加演示视频和最终测试工程。

---

## 安全说明

- 禁止将 API Key、SSH 私钥、本地配置和编译产物提交到仓库。
- 快照创建和恢复使用 SHA-256 校验。
- 底层 `snapshot restore` 必须显式传入 `--apply`；`fix --rollback` 和 `safe_run` 自动回滚只在用户显式发起恢复或已批准执行失败后触发。
- 回滚支持 `--expect-fingerprint`；存在 `transaction.json` 时，`fix --rollback` 必须确认当前工程仍等于成功修复后的 `postApplyFingerprint`，否则拒绝覆盖后续修改。
- 电气动作必须在上层计划中存在有效审批记录。
- `apply_plan` 是默认构建中唯一允许调用 EDA 组件更新和持久化 API 的可执行程序；`propose`、`set_value` 和 `rename_designator` 只读。
