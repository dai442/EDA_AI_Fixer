# 测试与验证

> 主入口见 [README](../README.md)。

## 工业验证基线

当前真实基线快照见 [validation/industrial-baseline.md](validation/industrial-baseline.md) 和 [validation/industrial-baseline.json](validation/industrial-baseline.json)。该快照由 `scripts/industrial_baseline.py` 从真实 `safety-reference-report.json` 收集，提交版本已剥离所有本地路径。

当前 2 个 measured 条目均来自同一可调数控电源源工程族，其中一个为导出的安全演示板，不代表 2 块独立真实板。后续需要继续加入独立板型，才能形成真正的工业验证集。

---

## 已验证场景

- 使用官方 CLI 打开 `.eprj3` 工程；
- 读取元件属性和引脚；
- 修改 Value 并等待落盘；
- Function Calling 生成 `set_property` 计划；
- 修改位号并检测冲突；
- 从重复位号计划自动生成并执行 `R1 -> R2` 重命名；
- 使用真实重复位号工程验证自动修复后问题消失；
- 篡改 RepairPlan 后审批被拒绝；
- 运行原生 DRC；
- 将已批准悬空引脚设置为 NC；
- DRC 目标错误从 `CHECKFLOATPIN` 消失；
- 网表按 Unique ID + 引脚号规范化后，验证连接关系符合动作预期；
- 检测全部引脚未连接的孤立器件，输出证据但不自动删除；
- 检测 `VCC/VDD/VIN/3V3/5V/12V` 等电源网络与地网络间缺少电容；
- 删除 DRC 指定的悬空导线后，若引脚网络发生非预期变化则自动恢复；
- 创建 SHA-256 快照、检测文件差异并完整恢复；
- 恢复后重新打开工程确认 Value 回到基线。
- 对真实 `.eprj3` 与 `.epro2` 工程副本执行两层变异测试：
  - 控制面 16 个对抗用例、2 个干净对照和快照回滚检查全部通过；
  - 真实工程 5 类变异全部检出（5/5），无漏检、无跳过、无错误；
  - 每个变异使用独立临时副本，源工程前后 SHA-256 一致；
  - 临时副本使用隐藏 headless 会话并自动关闭，不触碰已打开的工程窗口。
- 对真实 `.epro2` 工作副本执行修复与回滚评测：
  - 5 个变异中 2 个修复成功、1 个规划拦截、1 个策略拒绝、1 个因网表变化安全回滚；
  - 修复尝试 3 个，成功 2 个，修复成功率 66.7%；
  - 回滚检查 2 次（悬空线修复 + 显式位号冲突故障），2/2 通过，恢复后字节一致；
  - 跨原理图位号清单已纳入自动分配，避免分配到其他图页已占用的位号。
- 对真实 `.epro2` 工作副本执行强电/弱电间距只读验证：
  - 默认网络规则下未发现强电网络，安全间距告警为 0；
  - 使用临时测试网络映射时，`projected` 检出 2370 个对象对并聚合为 24 条网络对问题；
  - `same-layer` 跳过 267 个跨层候选对，保留 2121 个同层违规对象对并聚合为 20 条问题，投影重叠从 15 降为 0；
  - `projected` 运行前后源工程 SHA-256 校验一致，两轮检测均为只读操作。

---

## 自动化测试

构建后运行：

```bash
ctest --test-dir build --output-on-failure
```

当前工作副本完整 `ctest` 为 58 项。

当前测试覆盖策略门禁、强电/弱电网络分类与铜边几何、网络影响分类、文件工程快照与恢复、自适应熔断、事务回滚与 DRC 缩减识别、Web 中文映射、模型配置、检测合并、元件元数据、规则与器件语义、决策校验、Agent 上下文/计划/复盘/多模态视觉，以及变异、修复和回滚评测契约：

- `safety_clearance`：验证强/弱电网匹配、`5V`/`25V` 边界、2.54mm 阈值、直线/铜弧/过孔/旋转与圆角矩形焊盘/椭圆焊盘/正多边形焊盘及缺失边数回退/实心与网格覆铜/`pcb_PrimitiveFill`/孔洞距离、隔离器件排除、配置校验与未知键拒绝、生效配置回显、`projected/same-layer` 图层比较，以及按网络对聚合、Top-N 截断和告警排序；
- `safety_reference_contract`：验证自动基准板的网络、几何数量、模式预期和报告判定逻辑；
- `eight_layer_contract`：验证 4→8 层 `.epcb2` 补丁、无末尾换行兼容、幂等性、8+4 测试几何、两种模式判定、导出和保存后叠层检查；
- `detect_all_headless_contract`：验证 WSL/Windows 工程处理、`.epro2` 临时转换为 `.eprj3`、headless 会话创建与销毁、pinned 会话兼容和 `.eprj3` 免重复复制路径；
- `main_pipeline_contract`：验证主流程复用多 PCB 检测、项目位号汇总和统一可配置子进程超时；
- `safe_run_rollback`：验证动作失败、DRC 回归、SIGTERM 中断和后续外部修改冲突时都能安全终止或拒绝覆盖；
- `snapshot_fingerprint_contract`：验证目录工程与 `.epro2` 的稳定工程指纹及`restore --expect-fingerprint` 冲突保护；
- `safe_run_recovery`：验证持久化事务冷恢复的终态幂等、无修改中止、未知修改冲突和中断回滚续跑；
- `safe_run_cold_verify`：验证关闭后重新打开工程的 DRC 不一致会触发回滚；
- `safe_run_fault_injection`：验证 `apply_plan` 崩溃、`safe_run` 被 SIGKILL、目录不可写和文件大小限制下的安全失败；
- `fix_rollback_guard`：验证手动回滚只允许仍处于已验证后状态的工程；
- `safety_chain_contract`：验证默认构建不包含旧写入原型，且 `propose`、`set_value`、`rename_designator` 拒绝直接写入；
- `eda_cli_resolution`：验证 `EDA_CLI`、`PATH` 和家目录展开的跨环境 CLI 解析，并检查源码不含个人硬编码路径；
- `detect_safety_contract`：验证 `pcb_PrimitiveFill`、网格 `Poured`、覆铜板边检查、NGON 回退和规则回显契约，防止检测数据源再次被跳过；
- `visual_capture_contract`：验证强电/弱电与过孔间距证据的边界回传、双对象高亮、间距标尺和安全截图返回契约；
- `studio_contract`：验证 Studio 路由、CSRF、只读检测调用、异步任务/取消/刷新恢复、整页文件拖放、AI 研判面板、本地密钥存储、问题归组、工程隔离证据查询、展示模式、学术封面/图标、历史回放标记和禁止直接写入契约；
- `mutation_control_plane`：验证策略门禁、Agent 计划护栏、干净对照和快照回滚；
- `mutation_project_contract`：验证 `.eprj3/.epro2` 解析、临时 `.eprj3` 转换、变异应用、会话固定和报告契约。
- `repair_evaluation_contract`：验证修复决策路由、计划筛选和报告契约；
- `plan_project_designators`：验证自动位号分配会避开全工程已占用位号；
- `detect_project_designators`：验证 `.eprj3/.epro2` 全工程位号清单提取。

- `job_store_contract`：验证 SQLite 任务存储、状态流转、进度事件、心跳、取消请求和孤儿任务回收；
- `job_worker_contract`：验证检测 worker 的进度解析、成功/失败、取消和心跳契约；
- `web_detect_jobs_contract`：验证异步检测 API、CSRF、任务查询、成功结果和 404；
- `latest_detect_job_contract`：验证最新成功检测任务查询只选择 `detect` 与 `succeeded`；
- `studio_academic_contract`：验证学术封面/图标路由、静态资源认证和 token 重定向参数保留；
- `project_lock_contract`、`web_project_lock_contract`、`project_lock_cpp`、`cli_project_lock_contract`：验证 Python/C++ 工程锁身份、跨进程互斥、Web 项目操作和 CLI 写入持锁。

### 变异测试

变异测试是独立的外部评测工具，不进入 `fix/safe_run` 主执行链，也不修改源工程。

#### 控制面变异测试

无 EDA 环境的快速对抗测试，使用 16 个合成变异用例检查策略门禁、Agent 计划冲突、参数校验、允许动作、决策新鲜度、干净对照和快照回滚：

```bash
mkdir -p build/control-plane-mutation-report

python3 scripts/mutation_runner.py \
  --plan-bin build/plan \
  --snapshot-bin build/snapshot \
  --output-dir build/control-plane-mutation-report
```

输出：

```text
build/control-plane-mutation-report/mutation-report.json
build/control-plane-mutation-report/mutation-report.md
```

该层报告中的 `detectionRecall`、`detectorFalsePositiveRate` 和 `repairSuccess` 会明确标记为 `not-evaluated`，不会把控制面契约测试冒充成真实工程检测结果。

#### 真实工程变异测试

`scripts/eprj3_mutation_runner.py` 支持任意 `.eprj3` 文件夹/索引文件和 `.epro2` 归档。`.epro2` 只读，测试时会读取其中的 `.epru` 日志并在临时目录转换成 `.eprj3`，后续变异和检测全部在临时副本上执行。

先做不会启动 EDA 的 dry-run：

```bash
# .eprj3 工程
python3 scripts/eprj3_mutation_runner.py '/path/to/project.eprj3' --dry-run

# .epro2 工程
python3 scripts/eprj3_mutation_runner.py '/path/to/project.epro2' --dry-run
```

真实执行：

```bash
python3 scripts/eprj3_mutation_runner.py '/path/to/project.epro2'
```

多原理图、多图页时指定目标：

```bash
python3 scripts/eprj3_mutation_runner.py '/path/to/project.epro2' \
  --schematic '可调电源' \
  --page 'Sheet_1'
```

当前目录只含一个 `.eprj3/.epro2` 工程时，可省略工程路径：

```bash
cd '/path/to/project-dir'
python3 /path/to/EDA_AI_Fixer/scripts/eprj3_mutation_runner.py
```

脚本会自动查找 `lceda-pro` / `easyeda-pro`，也可以通过 `--cli` 或环境变量 `EDA_CLI` 显式指定。其他常用参数：

- `--baseline-detect FILE`：复用已有基线检测 JSON；
- `--mutations a,b,c`：只运行指定变异；
- `--timeout 600`：单次检测超时时间；
- `--work-root DIR`：指定临时副本目录；
- `--keep-workspace`：保留临时副本用于排查；
- `--visible-sessions`：显示临时窗口；默认使用隐藏 headless 会话。

当前内置 5 类真实工程变异：

| 变异器 | 预期问题码 | 注入方式 |
| --- | --- | --- |
| `duplicate_designator` | `DUPLICATE_DESIGNATOR` / `REPEATREFDES` | 将一个普通元件改成另一个已有位号 |
| `unassigned_designator` | `UNASSIGNED_DESIGNATOR` / `AUTOREFDES` | 清空一个普通元件的位号 |
| `disconnect_connected_pin` | `PIN_NO_NET_NO_NC` / `FLOATING_PIN` / `CHECKFLOATPIN` | 删除接触已连接引脚的导线线段 |
| `inject_dangling_wire` | `DANGLING_WIRE` / `SHOWDANDLING` | 移除引脚原连接，再创建一条带唯一网络名的单端开放导线 |
| `inject_floating_wire` | `SHOWFLOATING` | 在空白区域创建不带网络名的孤立导线 |

执行规则：

- 每个变异复制到独立临时名称，修改只写入副本；
- `.eprj3` 使用唯一索引名，`.epro2` 使用唯一外层文件名；
- 先 `open --headless` 创建隐藏会话，再通过 `EDA_FIXER_SESSION_ID` 强制 `context` 使用该准确会话；
- 检测结束后自动 `session close --destroy`；
- 运行前后对源工程做 SHA-256 校验，报告中的 `sourceUnchanged` 必须为 `true`；
- 报告区分 `caught`、`missed`、`skipped`、`error`，并输出新增问题、命中问题、基线/变异问题码统计、会话清理状态；
- 当所有变异都执行但漏检为 0 时命令返回 0；存在漏检、错误或源工程被改动时返回非 0。

默认报告位置：

```text
build/project-mutation-report/mutation-report.json
build/project-mutation-report/mutation-report.md
```

真实工程变异层验证的是“检测是否捕获注入问题”和“临时副本是否安全隔离”；变异后工程的修复成功率和失败回滚率由下面的修复与回滚评测单独验证，变异报告的 `repairSuccess` 仍标记为 `not-evaluated`。

#### 真实工程修复与回滚评测

`scripts/repair_evaluation.py` 在独立的临时工程副本上执行完整确定性链路：

```text
detect
  -> plan
  -> ready_for_auto 直接执行 / Confirm 走 approve
  -> safe_run --apply
  -> 成功：post-detect 二次确认问题消失
  -> 失败：snapshot restore --in-place 回滚并做 SHA-256/字节一致性验证
```

同时额外注入一个“把元件改名成已占用位号”的故障，验证 `safe_run` 的失败回滚路径。

dry-run（不启动 EDA）：

```bash
python3 scripts/repair_evaluation.py '/path/to/project.epro2' --dry-run
```

真实执行：

```bash
python3 -u scripts/repair_evaluation.py '/path/to/project.epro2' \
  --timeout 240
```

只评测部分变异或跳过显式回滚故障：

```bash
python3 -u scripts/repair_evaluation.py '/path/to/project.epro2' \
  --mutations duplicate_designator,disconnect_connected_pin \
  --skip-rollback
```

报告会区分以下状态：

| 状态 | 含义 |
| --- | --- |
| `repaired` | `safe_run` 成功且修复后检测确认目标问题消失 |
| `rolled_back` | 修复被执行或拒绝，安全链检测到失败并完成回滚 |
| `planner_blocked` | 规划器无法生成安全动作，未执行修复 |
| `policy_refused` | 问题码或动作不在策略允许范围，主动拒绝 |
| `error` | 评测或 EDA 执行异常 |

核心指标：

- `repairAttempts`、`repaired`、`repairSuccessRate`；
- `plannerBlocked`、`policyRefused`；
- `rollbackAttempts`、`rollbackSuccesses`、`rollbackRate`；
- 每次回滚的 `recoveryVerified`、`bytesIdentical`、失败阶段与原因；
- `sourceUnchanged` 和 `cleanup.sessionErrors`。

安全与回滚策略：

- `.epro2` 全程只读，先在临时目录转换为 `.eprj3`；`.eprj3` 也只操作临时副本；
- 使用隐藏 headless 会话，并在结束后自动关闭；
- `safe_run --keep-server` 在回滚时只关闭本次隐藏会话，不停止用户已经打开的 EDA；
- `snapshot restore --in-place` 先备份到 rescue，再按文件覆盖、删除多余文件并做 SHA-256 全量校验，不依赖重命名整个工程目录；因此即使 Windows EDA 仍持有目录句柄也能安全回滚；
- 自动位号规划通过 `detect_all` 汇总的 `projectDesignators` 避开整个工程内已占用的位号，避免跨原理图位号冲突。

默认报告位置：

```text
build/project-repair-report/repair-report.json
build/project-repair-report/repair-report.md
```
