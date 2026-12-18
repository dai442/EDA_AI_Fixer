[![CI](https://github.com/dai442/EDA_AI_Fixer/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/dai442/EDA_AI_Fixer/actions/workflows/ci.yml)

# EDA_AI_Fixer

> **嘉立创比赛作品，禁止抄袭。**

可验证、可回滚的嘉立创 EDA DRC/ERC 分级修复 Agent。

EDA_AI_Fixer is a safety-oriented agent prototype for inspecting and repairing
EasyEDA Pro projects. The LLM proposes structured actions; deterministic C++
tools execute only policy-approved changes and verify the result.

> 当前版本是阶段性原型。项目主动限制自动修改范围，不承诺自动修复所有
> DRC/ERC 问题，也不允许大模型直接改写工程文件。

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

## 已实现能力

| 模块 | 当前能力 |
| --- | --- |
| 统一入口 | `eda-fixer` 命令行 |
| 一条命令修复 | `fix` 自动检测、安全动作、交互审批和 3 轮推进 |
| 工程上下文 | 从 `.eprj3` 自动打开工程并解析 session、project、schematic、page |
| 运行状态 | `run` 检测后创建快照、计划和可恢复的 run-state |
| 恢复执行 | `resume` 加载运行状态、审批并继续 safe-run |
| 多轮推进 | 执行后自动检测/规划下一轮，自动动作可连续执行，上限 3 轮 |
| 工程读取 | 查询元件、属性、引脚和原理图图页 |
| 原生 DRC | 打开图页、等待画布一致、运行 DRC、解析规则 |
| 强电/弱电安全间距 | 可配置强电/弱电网络规则和 `projected/same-layer` 图层模式，按铜边计算直线走线、铜弧、焊盘、过孔和实际覆铜间距；按网络对聚合报告，低于阈值时返回 `Refuse` 并触发“禁止自动放行”的工程筛查门禁（不等同于认证级制造签核） |
| 视觉证据 | `visual_capture` 从真实 EDA 渲染区域截图，对强电/弱电和不同网络过孔冲突绘制对象高亮、间距标尺和“高风险 / 禁止自动放行”筛查横幅（历史截图中的“禁止打样”仅表示工程筛查阻断，不等于认证结论） |
| 风险策略 | `auto / confirm / suggest / refuse` 四级分类 |
| Function Calling | DeepSeek 生成受约束的结构化属性修改计划 |
| 属性修改 | Value 修改、保留属性过滤、持久化等待和回读 |
| 位号自动规划 | 结合当前页与全工程位号占用情况分配最小可用编号 |
| 位号修改 | 冲突检查、格式检查、自动/手动修改和回读 |
| 审批门禁 | 仅允许策略白名单中的动作 |
| 审批绑定 | 绑定快照哈希、计划哈希、DRC 指纹和过期时间 |
| 引脚连接 | 将已批准的悬空引脚连接到用户明确指定的现有网络 |
| NC 修复 | 对已批准的悬空引脚设置 `noConnected` |
| 缺失值修复 | 对已批准的 `MISSING_VALUE` 显式写入 `Value` 并回读验证 |
| 悬空导线 | 对已批准的 DRC 导线组执行定向删除，并检查网表不变 |
| DRC 回归 | 使用稳定指纹比较 resolved/persisting/introduced |
| 网表语义门禁 | 规范化 Unique ID、引脚和网络，拦截非预期连接变化 |
| 设计意图诊断 | 网表级孤立器件和电源缺失去耦检测，仅给建议 |
| 协同问题分析 | 同一元件的多个问题形成 `review_together` 组，提示整体评审 |
| 事务总控 | `safe-run` 校验基线、执行、回归检查、失败恢复 |
| 回滚回归测试 | 覆盖 `apply_plan` 失败、DRC 回归、SIGTERM、外部修改冲突、SIGKILL、目录不可写、文件大小限制和手动回滚保护 |
| 快照 | 完整工程复制、SHA-256 清单和完整性校验 |
| 差异与恢复 | 文件差异比较、rescue 备份和快照恢复 |
| 运行指标 | 成功率、回滚率、动作分布、问题类型和选择来源统计 |
| 变异测试 | 控制面 16 个对抗用例 + 任意 `.eprj3/.epro2` 副本 5 类结构变异，输出 JSON/Markdown 报告 |
| 修复与回滚评测 | 在真实工程副本上执行 `detect -> plan -> approve -> safe_run -> detect`，统计修复成功率与失败回滚率 |
| 跨进程工程锁 | Python/C++ 共用 FNV-1a 64 位工程锁身份，覆盖 Web、`safe_run`、`apply_plan`、快照恢复、`fix --rollback` 和检测 worker |
| 持久化后台任务 | SQLite 任务存储、检测 worker、阶段进度/事件、心跳、取消、孤儿任务回收和 Studio 异步检测 |
| 事务一致性 | `transaction.json` 写前日志、原子 JSON、写入后指纹、冷启动重开 DRC 复测、冲突拒绝恢复和事务冷恢复 |
| Windows 桌面 Studio | Windows 启动器、自动拉起 WSL 服务、Edge/Chrome `--app` 独立窗口、全屏按钮和桌面 Replay 快捷方式 |
| Studio 学术展示 | `?demo=1` 学术研究风格、原创 Figure 1 封面、方法边界/验证流程面板、历史真实运行回放和自定义图标 |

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

## 工业适用边界与规则成熟度

EDA Fixer 当前定位是“确定性工程筛查与安全修复门禁”，不是默认具备认证资格的制造签核平台。

| 等级 | 定义 | 当前允许的门禁语义 |
| --- | --- | --- |
| L3 认证规则 | 具有明确标准、版本、适用范围、假阴性验证和责任主体 | 可作为正式制造签核门禁，允许使用“禁止打样” |
| L2 工程筛查 | 有确定性实现和测试，但未完成认证 | 可阻断自动修复和自动放行，需人工或认证工具复核，不得表述为认证结论 |
| L1 启发式建议 | DFM、去耦距离、孤立器件等建议 | 仅作建议，不单独阻断发布 |

当前 `HIGH_LOW_VOLTAGE_CLEARANCE` 属于 L2 工程筛查：二维铜边间距不等于认证级 clearance/creepage。默认界面使用“2D 工程筛查 · 禁止自动放行 · 非认证签核”；只有经过完整性验证和独立评审的 L3 认证规则包才允许显示“禁止打样”。

详见 [INDUSTRIAL_BOUNDARIES.md](INDUSTRIAL_BOUNDARIES.md)。

## 工业验证基线

当前真实基线快照见 [validation/industrial-baseline.md](validation/industrial-baseline.md) 和 [validation/industrial-baseline.json](validation/industrial-baseline.json)。该快照由 `scripts/industrial_baseline.py` 从真实 `safety-reference-report.json` 收集，提交版本已剥离所有本地路径。

当前 2 个 measured 条目均来自同一可调数控电源源工程族，其中一个为导出的安全演示板，不代表 2 块独立真实板。后续需要继续加入独立板型，才能形成真正的工业验证集。

## 构建

推荐环境：Ubuntu / WSL2、CMake 3.20+、支持 C++17 的 GCC。

```bash
sudo apt update
sudo apt install -y build-essential cmake libssl-dev

cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j"$(nproc)"
```

常用构建产物：

```text
build/eda-fixer
build/context
build/decide
build/visual_capture
build/run
build/resume
build/fix
build/detect
build/inspect
build/set_value
build/rename_designator
build/propose
build/plan
build/approve
build/apply_plan
build/safe_run
build/snapshot
```

旧原型 `agent`、`test_api`、`test_llm` 已从默认构建移除。`propose` 始终
只读；`set_value` 和 `rename_designator` 仅保留只读预检，传入 `--apply`
会被明确拒绝。所有真实写入统一经过 `plan -> approve -> safe_run -> apply_plan`。

`build/`、`runs/`、`models.json`、`rules.json`、`device-semantics.json`、
`web/server.log`、Python 缓存和本地虚拟环境均已加入 `.gitignore`，不应提交。

## 环境变量

```bash
# 可选：自定义嘉立创 EDA CLI 路径
export EDA_CLI='/mnt/c/Users/<user>/AppData/Local/Programs/lceda-pro/lceda-pro.exe'

# 可选：子进程超时秒数，默认 900，可配置范围为 1..86400
export EDA_FIXER_SUBPROCESS_TIMEOUT_SECONDS=900

# 可选：Web 单次修复请求超时；默认等于子进程超时 + 120 秒
export EDA_FIXER_WEB_COMMAND_TIMEOUT_SECONDS=1020

# 可选：Web 取消请求后等待回滚完成的宽限期，默认 300 秒
export EDA_FIXER_CANCEL_GRACE_SECONDS=300

# 仅 Function Calling 示例需要，不要把密钥写入源码或提交仓库
export DEEPSEEK_API_KEY='<your-key>'
```

未设置 `EDA_CLI` 时，所有 C++ 程序使用同一解析逻辑：依次检查 `PATH` 中的
`lceda-pro`/`easyeda-pro`、`LOCALAPPDATA`、WSL 下常见的 Windows 安装目录，
最后回退到 `lceda-pro` 命令名。源码和构建配置中不包含个人用户名或固定
Windows 盘符路径。

该超时用于 EDA CLI 调用、检测、快照、审批和事务执行等确定性子进程，非法
值会回退到默认值。Web 默认请求超时会晚于内层子进程超时触发，取消后先发送
`SIGTERM` 并等待回滚宽限期，只有宽限期耗尽才发送 `SIGKILL`。`safe_run`
收到 `SIGINT` 或 `SIGTERM` 时会尽快终止当前子进程，关闭本次 EDA 会话，并用
运行前快照执行回滚和一致性校验；外层不会再用固定 120 秒超时直接杀掉正在
提交的事务。

### 工程锁与桌面入口环境变量

```bash
# 可选：工程锁目录，默认 eda-fixer-locks-<uid>
export EDA_FIXER_LOCK_ROOT="/tmp/eda-fixer-locks"

# 仅由已持锁的父进程传给子进程；普通调用不要手动设置
export EDA_FIXER_PROJECT_LOCK_HELD=1

# 可选：Web 服务地址、端口与访问 token
export EDA_WEB_HOST="127.0.0.1"
export EDA_WEB_PORT="8787"
export EDA_WEB_TOKEN="your-local-token"
```

桌面启动器读取 Windows 环境中的 `EDA_WEB_PORT` 和 `EDA_WEB_TOKEN`。如果自定义端口或在 WSL 中启用 token，请确保 Windows 与 WSL 侧配置一致；否则可先在浏览器中访问带 token 的 URL 建立会话 Cookie。

## 使用流程

### 推荐：一条命令修复

默认只生成计划和快照：

```bash
./build/eda-fixer fix \
  --project '/path/to/project/project.eprj3' \
  --schematic 'Schematic1' \
  --page 'P1' \
  --runs-root runs
```

增加 `--apply` 后会：

1. 自动执行 `ready_for_auto` 动作；
2. 交互展示需要人工确认的电气问题；
3. 执行选择后的动作；
4. 运行 DRC、网表、持久化验证；
5. 自动进入下一轮，最多 3 轮；
6. 失败或收到 `SIGINT`/`SIGTERM` 时恢复运行前快照。

```bash
./build/eda-fixer fix \
  --project '/path/to/project/project.eprj3' \
  --schematic 'Schematic1' \
  --page 'P1' \
  --runs-root runs \
  --apply
```

查看最近一次运行状态，不会打开 EDA：

```bash
./build/eda-fixer fix --status
```

### 本地 Web 控制台

Web 控制台只是现有 CLI 的本地操作界面，不复制安全执行逻辑，也不直接修改
工程文件。推荐使用后台启动脚本：

```bash
./web/start.sh
```

浏览器打开：

```text
http://localhost:8787
http://localhost:8787/studio
```

停止服务：

```bash
./web/stop.sh
```

后台日志写入 `web/server.log`。如果服务异常退出，页面会明确提示后端不可达，
而不是只显示 `Failed to fetch`。

页面支持工程检测、问题卡片、动作选择、连接网络、属性值、执行结果、状态、
历史、运行指标、安全统计、报告、差异和最新运行回滚。默认只监听
`127.0.0.1`，不提供远程账号或云端工程上传；服务会校验 Host、Origin，并为
浏览器请求注入随机会话 CSRF 令牌，修改类请求会串行执行，避免并发改写同一工程。

#### Studio 可视化体检

`/studio` 是面向演示和日常检查的只读入口。输入工程路径后，页面会自动调用
现有 `/api/detect`，遍历全部 PCB 并展示强电/弱电安全间距、“禁止自动放行”工程筛查结论、
覆铜/过孔统计、风险排序、最危险对象对和完整检测证据。检测由确定性 C++
与规则引擎执行，不调用云端模型，也不需要先和 AI 对话；源工程不会被修改，
也不会创建修复快照。

Studio 会把同类问题折叠为一张问题类型卡片，在右侧切换该类问题涉及的板卡、
位号或网络，避免数十条重复卡片铺满页面。

安全证据区不再在首页预加载固定截图，而是位于检测结果中。检测完成后，Studio
通过 `/api/studio-evidence` 只查询当前工程是否已有证据；没有证据时显示
“生成安全证据图”按钮。点击后 `/api/studio-evidence/capture` 会使用当前工程
最危险的强电/弱电间距问题打开 EDA，调用 `visual_capture` 生成真实标注 PNG，
不调用视觉决策模型。该证据生成流程同样使用 Windows 临时工程副本和托管 headless 会话，完成后关闭会话并清理副本，不修改源工程。PNG 与工程路径和文件状态绑定的哈希目录保存于
`runs/studio-evidence/`，因此换工程后不会显示其他工程的旧图，切回原工程时
可以恢复该工程已有证据。生成的图片会同时显示在证据区和问题详情中，支持点击
查看大图，接口不暴露工程源路径。

浏览器出于安全限制，拖入的文件对象只暴露文件名，不能直接读取完整本地路径。Studio 在只得到文件名时会调用只读接口 `POST /api/studio/resolve-drop`，只在仓库 `build/`、Windows 桌面工程目录以及 `EDA_STUDIO_DROP_ROOTS` 指定的 WSL 目录中，按文件名、大小和工程完整性做唯一匹配；`.eprj3` 索引只有同目录存在 `pcb/` 或 `sch/` 时才视为有效工程。唯一匹配会自动填写完整路径并开始检测；无匹配或存在多个完整同名工程时会提示粘贴完整 WSL 路径，不执行猜测。拖入整个工程文件夹时按目录名解析内部索引。可选桌面宿主仍可通过 `window.studioBridge.getPathForFile(file)` 直接提供真实路径。对于位于 WSL 文件系统的工程，`detect_all.py` 会在打开 headless EasyEDA 会话前自动复制到 Windows 临时目录，检测结束后关闭会话并清理副本，避免 EasyEDA/CMD 无法打开 UNC 路径；`/mnt/c` 下的工程不会重复复制。

完整的控制台也会在工具栏提供“Studio 可视化体检”入口。

演示时可生成一键自动检测链接（工程路径需要做 URL 编码）：

```text
http://localhost:8787/studio?project=%2Fpath%2Fto%2Fproject.epro2&autostart=1
```

Studio 首版只负责只读体检和证据展示。任何写入仍必须回到完整控制台或 CLI，
经过 `plan -> approve -> safe_run -> apply_plan` 人工审批链路。

如果确实需要从 WSL/局域网访问，必须显式指定非回环监听地址和访问令牌：

```bash
export EDA_WEB_HOST=0.0.0.0
export EDA_WEB_TOKEN='请替换为足够长的随机字符串'
./web/start.sh
```

首次打开页面时在地址后附加一次 `?token=<EDA_WEB_TOKEN>`，服务端会设置
`HttpOnly` 会话 Cookie 并跳转回首页。`runs/` 目录由服务端 `--runs-root`
或 `EDA_RUNS_ROOT` 决定，页面和 API 不能指定任意外部路径；如使用主机名访问，
可通过 `EDA_WEB_ALLOWED_HOSTS` 显式加入允许的 Host。不要把无令牌的服务直接
暴露到不可信网络。

### 视觉证据截图

`visual_capture` 使用当前 headless 会话打开目标 PCB，按问题证据坐标自动缩放到相关区域，再从 EDA 获取真实渲染图。强电/弱电问题会读取 `highVoltageObject` 和 `lowVoltageObject` 的 `boundsMil`，分别用红色/蓝色框高亮并显示实测间距、要求间距和 `Refuse` 横幅；`VIA_CLEARANCE_CONFLICT` 会对两个过孔做同样的双对象标注。返回结果中的 `annotationMode` 为 `safety-copper-pair` 时表示使用了安全证据叠加层，普通目标仍保持中心十字准星标注。

命令行或 Web 都可以查看运行指标：

```bash
./build/eda-fixer fix --metrics --limit 20
./build/eda-fixer fix --metrics --limit 20 --metrics-format json
```

指标会写入 `runs/metrics.md` 和 `runs/metrics.json`，包括问题类型、动作
分布、选择来源、成功率和自动回滚率，以及强电/弱电违规对象对、重叠对象对、
网格覆铜、`pcb_PrimitiveFill`、板边、过孔间距等安全统计。Web 控制台的
“安全统计”按钮会读取同一份 `security` 指标。

只明确批准第一轮中的一个动作，其余确认项自动跳过：

```bash
./build/eda-fixer fix \
  --project '/path/to/project/project.eprj3' \
  --schematic 'Schematic1' \
  --page 'P1' \
  --runs-root runs \
  --apply \
  --select-code 'FLOATING_PIN=set_no_connect'
```

`--select-code` 只在当前运行中匹配唯一的同类问题；如果同类问题多于一个，
程序会拒绝并要求使用稳定指纹：

```bash
--select-fingerprint \
  'rule=CHECKFLOATPIN|primitives=<pin-id>=connect_pin'
```

`--select ISSUE_ID=ACTION` 仍然保留，但 `issueId` 只保证在单次运行内稳定，
跨运行自动化应优先使用代码或指纹选择。所有选择只绑定当前审批轮次；进入
下一轮后会停止并保留新的待审批项，避免编号复用造成误操作。

将悬空引脚连接到现有网络时，必须显式指定 `--target-net`：

```bash
./build/eda-fixer fix \
  --project '/path/to/project/project.eprj3' \
  --schematic 'Schematic1' \
  --page 'P1' \
  --runs-root runs \
  --apply \
  --select-code 'FLOATING_PIN=connect_pin' \
  --target-net '$1N1'
```

交互模式会在选择 `connect_pin` 后列出当前工程已有网络。程序不会创建新的
目标网络，也不会猜测连接意图；批准记录会绑定 `targetNet`，执行后只允许
目标引脚发生预期的网络变化。

修复 `MISSING_VALUE` 时必须显式指定属性和值：

```bash
./build/eda-fixer fix --resume latest \
  --apply \
  --select-code 'MISSING_VALUE=set_property' \
  --property Value \
  --value 10K
```

当前只开放 `Value` 属性，避免在未知属性语义下扩大写入面。审批记录会绑定
`property` 和 `propertyValue`；执行后必须回读为目标值，且网表不得发生任何
连接变化。

查看最近运行历史：

```bash
./build/eda-fixer fix --history --limit 10
```

只读比较当前工程与某次运行前快照：

```bash
./build/eda-fixer fix --diff '<run-id>'
```

比较最近一次运行：

```bash
./build/eda-fixer fix --diff latest
```

`--diff` 不会启动 EDA 或修改工程；输出中的 `identical`、`modified`、
`added` 和 `removed` 可直接用于查看某次运行究竟改动了哪些文件。

查看自动生成的工程修复报告：

```bash
./build/eda-fixer fix --report latest
```

指定运行：

```bash
./build/eda-fixer fix --report '<run-id>'
./build/eda-fixer fix --report latest --report-format json
```

每次 `fix` 结束都会在运行目录生成 `report.md` 和 `report.json`。报告只读取
已有产物，不启动 EDA；内容包含问题、候选/最终动作、选择来源、审批指纹、
网表变化、DRC 回归、属性回读、证据文件和回滚信息。

同一元件上存在多个问题时，计划会生成 `coordinationGroups`，每个动作带有
`coordinationGroupId` 和关联 Issue。系统不会擅自把多个电气动作绑定执行，
但会在命令行和报告中明确提示这些修复应一起评审，避免只处理部分问题时
掩盖整板影响。

回滚指定运行前的快照：

```bash
./build/eda-fixer fix --rollback '<run-id>'
```

回滚最近一次运行：

```bash
./build/eda-fixer fix --rollback latest
```

回滚会先关闭 EDA，将当前工程备份为工程目录同级的 `*-rollback-*` rescue，
再恢复运行快照并执行完整比较。成功后 `fix --status` 会显示
`rolledBack: true`。

继续一个停在待审批状态的运行：

```bash
./build/eda-fixer fix --resume '<run-id>' --apply
```

继续最近一次运行：

```bash
./build/eda-fixer fix --resume latest --apply
```

`--resume` 会复用同工程的活动 EDA 会话；会话不存在时会自动重新打开工程。
恢复运行时也可以使用 `--select` 明确批准当前这一轮的动作，进入下一轮后
仍会停止并等待人工确认。

只执行安全自动动作、遇到确认项立即停止：

```bash
./build/eda-fixer fix \
  --project '/path/to/project/project.eprj3' \
  --safe-auto \
  --apply
```

### 0. 自动创建一次检测运行

```bash
./build/eda-fixer run \
  --project '/path/to/project/project.eprj3' \
  --schematic 'Schematic1' \
  --page 'P1' \
  --runs-root runs
```

运行目录包含：

```text
context.json
snapshot/
round-1-detect.json
round-1-plan.json
run-state.json
trace.jsonl
```

审批后继续同一运行：

```bash
./build/eda-fixer resume \
  --run-id '<run-id>' \
  --issue-id 'issue-2' \
  --action 'set_no_connect' \
  --note 'approved'

./build/eda-fixer resume \
  --run-id '<run-id>' \
  --apply
```

若下一轮只有 `ready_for_auto` 动作，`resume --apply` 会自动继续；
一旦出现 `awaiting_approval`、无动作或达到 3 轮，Agent 会停止并更新
`run-state.json`。

### 1. 打开工程并获取会话

```bash
"$EDA_CLI" open --path '/path/to/project/project.eprj3' | cat
```

后续命令需要返回的 `sessionId`，以及工程、原理图和图页名称。

### 2. 检测元件和原生 DRC

```bash
./build/eda-fixer detect \
  --session '<session-id>' \
  --project-id '<project-uuid>' \
  --schematic 'Schematic1' \
  --page 'P1' \
  > /tmp/eda-detect.json
```

输出包含：

- 元件位号、Value、图元 ID；
- 原生 DRC 规则和涉及的图元；
- 每个问题的风险策略；
- `autoRepairable` 和 `requiresHumanApproval`。

### 3. 生成分级计划

```bash
./build/eda-fixer plan \
  --input /tmp/eda-detect.json \
  > /tmp/eda-plan.json
```

电气问题会返回 `awaiting_approval`，不会被自动执行。

### 4. 人工批准

```bash
./build/eda-fixer approve \
  --input /tmp/eda-plan.json \
  --issue-id 'issue-2' \
  --action 'set_no_connect' \
  --output /tmp/eda-approved-plan.json \
  --snapshot-root '/path/to/project-snapshot' \
  --note 'R1 pin 1 should be intentionally unconnected'
```

审批命令只记录决定，不修改工程。

审批记录会绑定：

- 快照清单 SHA-256；
- 规范化 RepairPlan 哈希；
- 目标 DRC 指纹；
- 24 小时过期时间。

计划、目标或快照发生变化后，旧审批会被拒绝执行。

### 5. 执行已批准计划

先预览：

```bash
./build/eda-fixer apply-plan \
  --plan /tmp/eda-approved-plan.json \
  --session '<session-id>' \
  --project-id '<project-uuid>' \
  --schematic 'Schematic1' \
  --page 'P1' \
  --snapshot-root '/path/to/project-snapshot'
```

确认无误后执行：

```bash
./build/eda-fixer apply-plan \
  --plan /tmp/eda-approved-plan.json \
  --session '<session-id>' \
  --project-id '<project-uuid>' \
  --schematic 'Schematic1' \
  --page 'P1' \
  --snapshot-root '/path/to/project-snapshot' \
  --apply
```

执行器会重新运行原生 DRC，并回读目标引脚 NC 状态。

### 5.1 事务式安全执行

`safe-run` 校验工程与快照一致后，执行已批准计划，并比较 DRC 指纹：

```text
resolved    已解决的问题
persisting  仍存在的问题
introduced  新引入的问题
```

成功条件：

- 目标 DRC 指纹必须消失；
- `introduced` 必须为空；
- 网表变化必须符合动作预期；
- 文档必须显式保存并完成持久化；
- 工程文件哈希必须发生变化。

```bash
./build/eda-fixer safe-run \
  --plan /tmp/eda-approved-plan.json \
  --session '<session-id>' \
  --project-id '<project-uuid>' \
  --schematic 'Schematic1' \
  --page 'P1' \
  --project-path '/path/to/project' \
  --snapshot-root '/path/to/project-snapshot' \
  --rescue '/path/to/project-rescue' \
  --apply
```

执行器会先关闭原 EDA 会话并记录工程写入后的 SHA-256 指纹，再以 `--new-session` 新开工程并执行 `context --drc` 冷启动复测。会话内 DRC 与重开后的 DRC 指纹集合必须完全一致；失败、回归或指纹不一致时，总控会携带 `--expect-fingerprint` 恢复快照并再次校验。

每次真实写入还会在计划目录原子维护 `transaction.json`（临时文件、`fsync`、同目录 `rename`）：

- `applying`：准备写入，记录 `preApplyFingerprint`；
- `verifying`：已记录关闭会话后的 `postApplyFingerprint`；
- `verified`：会话内 DRC、持久化变化和冷启动 DRC 均通过；
- `rolling_back`：已记录待回滚指纹，准备恢复；
- `rolled_back`、`aborted`、`conflict`、`rollback_failed`：终态或需人工处理状态。

恢复前会再次核对当前工程指纹。若成功修复后用户又做了修改，自动回滚和 `fix --rollback` 都会拒绝覆盖，并保留当前工程；需要处理时由人工比较 rescue 与当前版本。

中断后恢复持久化事务：

```bash
./build/eda-fixer safe-run \
  --recover-transaction /path/to/run/transaction.json
```

`--recover-transaction` 是幂等的：`verified`、`rolled_back`、`aborted` 返回 `already_terminal`；`applying`、`verifying` 只有在工程仍等于写入前指纹时才标记 `aborted`；其他无法证明修改归属的情况标记 `conflict`，不会覆盖工程。

### 6. 创建快照

```bash
./build/eda-fixer snapshot create \
  --project '/path/to/project' \
  --target '/path/to/project-snapshot'
```

### 7. 比较差异

```bash
./build/eda-fixer snapshot compare \
  --project '/path/to/project' \
  --root '/path/to/project-snapshot'
```

### 8. 恢复

手动恢复前建议关闭编辑器会话并停止服务；`safe_run` 自动回滚会使用
`--in-place` 文件级恢复，可在 Windows EDA 仍持有目录句柄时执行。

```bash
"$EDA_CLI" session close --session '<session-id>' --destroy | cat
"$EDA_CLI" stop | cat
```

先预览：

```bash
./build/eda-fixer snapshot restore \
  --project '/path/to/project' \
  --root '/path/to/project-snapshot' \
  --rescue '/path/to/project-rescue'
```

确认后执行：

```bash
./build/eda-fixer snapshot restore \
  --project '/path/to/project' \
  --root '/path/to/project-snapshot' \
  --rescue '/path/to/project-rescue' \
  --in-place \
  --apply
```

默认恢复会先把当前工程整体移动到 rescue 目录，再重建快照内容并校验哈希；
传入 `--in-place` 时先在 rescue 保存当前文件，再按文件覆盖、删除多余文件并做
SHA-256 全量校验，不依赖重命名工程目录。

`snapshot restore --expect-fingerprint <sha256>` 会在救援备份和写入之前校验当前工程指纹；不匹配则拒绝恢复。`fix --rollback` 和 `safe_run` 自动恢复都使用该保护。

## LLM 属性修改示例

`propose` 使用 Function Calling 生成受限 `set_property` 计划：

```bash
./build/eda-fixer propose \
  --session '<session-id>' \
  --project-id '<project-uuid>' \
  --schematic 'Schematic1' \
  --page 'P1' \
  --designator 'R1' \
  --request 'Change R1 Value to 1K'
```

`propose` 始终只读，仅输出经过字段校验的计划；传入 `--apply` 会直接报错。
任何工程写入都必须走 `plan -> approve -> safe_run -> apply_plan` 链路。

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

## 下一阶段

1. 为真实 EDA 多轮会话补充更细的取消与失败诊断；确定性子进程已有可配置超时，`safe_run` 已覆盖中断回滚。
2. 增加更复杂的多轮运行、网表拒绝和中断恢复自动化测试。
3. 完成未分配位号的真实工程自动分配与修复验证。
4. 为去耦和孤立器件增加更多正反例测试与置信度评估。
5. 扩展自动强电/弱电基准板，增加网格覆铜、`pcb_PrimitiveFill` 和规则回显的真实 EDA 回归，并补齐特殊焊盘分层外形和认证级爬电/电气间隙评估。
6. 为 Web 运行指标增加图形化趋势看板。
7. 增加演示视频和最终测试工程。

## 安全说明

- 禁止将 API Key、SSH 私钥、本地配置和编译产物提交到仓库。
- 快照创建和恢复使用 SHA-256 校验。
- 底层 `snapshot restore` 必须显式传入 `--apply`；`fix --rollback` 和 `safe_run` 自动回滚只在用户显式发起恢复或已批准执行失败后触发。
- 回滚支持 `--expect-fingerprint`；存在 `transaction.json` 时，`fix --rollback` 必须确认当前工程仍等于成功修复后的 `postApplyFingerprint`，否则拒绝覆盖后续修改。
- 电气动作必须在上层计划中存在有效审批记录。
- `apply_plan` 是默认构建中唯一允许调用 EDA 组件更新和持久化 API 的可执行程序；`propose`、`set_value` 和 `rename_designator` 只读。

## License

MIT

## 电气与 PCB 语义门禁

检测器除原生 DRC 外，还会分析：

- 同一网络上的多个 Output 驱动。
- 自动遍历工程内的全部 PCB，并合并板级检测结果。
- 电源网络是否识别到电源标志或供电来源。
- 未连接且未标记 NC 的引脚。
- 上拉、下拉配置冲突。
- 电源引脚附近的有效去耦电容。
- 不同网络 Via 铜边间距。
- Via 与不同网络实际覆铜的间距。
- 强电与弱电网络的直线走线、铜弧、焊盘、过孔铜边二维间距，支持全层投影和按铜层比较；默认阈值 `2.54mm`，不足时输出 `HIGH_LOW_VOLTAGE_CLEARANCE`，策略固定为 `Refuse`，提示“强电与弱电安全间距不足，禁止打样”；同一强电/弱电网络对合并为一条问题。
- 强电/弱电网络模式可通过 `rules.json` 配置；光耦、变压器、继电器、Y 电容、连接器等隔离器件可按位号或器件名排除。
- 当前铜边几何范围：直线 Track 按带宽度的线段；铜弧按受控弦段胶囊链计算，并增加最大弓高作为保守半径，保证近似铜体覆盖真实铜弧；过孔按圆；长圆（`OVAL`）焊盘按精确胶囊形；矩形（`RECT`）读取第 4 个圆角比例，无圆角按精确矩形、`round=100` 按精确胶囊/圆，中间圆角使用外接 32 边切线多边形保守近似；椭圆（`ELLIPSE`）使用外接 24 边形保守近似；正多边形（`NGON`）读取真实边数并按同直径外接圆保守处理，缺少合法边数时才降为圆假设。实心 `Poured` 和铜层 `pcb_PrimitiveFill` 按 2mil 边界采样环和 nonzero winding 处理外轮廓与孔洞；网格 `Poured` 的网格线按带宽度的胶囊链计算并增加 1mil 采样余量，`pcb_PrimitiveFill` 网格模式按外轮廓包络保守处理。`POLYGON` 复杂焊盘暂不参与计算；特殊焊盘仅按基础 `getState_Pad` 外形计算，不读取分层特殊外形。
- 铜到板框边缘距离。
- 小于 `0.15mm` 的极细走线。
- 盘中孔等可能增加制造成本的工艺。
- 多段 Layer 11 板框自动拼接，并聚合盘中孔焊盘组。
- 自动识别正负号、DP/DM、_P/_N 差分网络，检查 Track 走线长度差；默认允许 5mil，可通过 `EDA_DIFF_PAIR_SKEW_MIL` 调整；当前不包含过孔长度。
- 多 PCB 聚合结果分别保留每板差分对计数，并汇总到 `pcb.diffPairDiagnostics`。
- Value 为空时，如果存在有效器件名称、Device 或厂家料号，不判定为元件参数缺失。
- `run/fix/resume` 的检测与复盘检测统一调用 `scripts/detect_all.py`，自动检测
  全部 PCB、合并板级结果，并把全工程 `projectDesignators` 写入检测产物供
  `plan` 使用；直接运行 `detect_all.py --stream-progress` 或 Web 只读检测时会
  在终端输出当前 PCB 进度。
- 多 PCB 合并时，PCB 来源问题的 `fingerprint` 会增加稳定板级作用域（优先使用
  `pcbUuid`，缺失时使用名称和索引），原始指纹保存在 `baseFingerprint`；
  `plan/run/resume` 同时保留 `pcbIndex`、`pcbName`、`pcbUuid` 和 `pcbScope`，
  避免不同板上的同类问题在审批和 `--select-fingerprint` 时发生冲突。
- 自动推断盘中孔、孤立封装等问题的设计意图，并输出意图置信度、判断依据、其他可能解释和人工复核标记。
- 盘中孔意图结合父器件类别、焊盘网络、过孔数量和焊盘尺寸，区分电容接地回流、有源器件散热/载流、连接器载流和信号换层等用途。
- 去耦问题结合最近电容容值、实际距离、电源网络和消费器件，区分高频本地去耦、本地旁路、储能/瞬态支撑及电源入口去耦缺失。
- 差分对意图识别支持 USB、CAN、RS-485、差分时钟、LVDS、以太网和通用差分，并输出接口置信度、审查重点和其他可能接口。
- `.epro2/.eprj3` 工程归档可作为 PCB API 的属性回退来源，恢复孤立封装的 Value、名称和厂家料号。
- 电源主干线宽小于 `0.2mm`。
- PCB 实际布局中的去耦电容距离。
- 原理图和 PCB 之间的孤立封装。
- 盲孔、埋孔等跨层工艺成本。

不可靠或数据不足的检查会明确标记为跳过，不自动生成违规。

### 可配置参数

```bash
# 去耦距离，默认 5mm，可配置 5-10mm
export EDA_DECOUPLING_RADIUS_MM=5

# Via/覆铜/板边检查间距，默认 0.2mm，可配置 0.05-1mm
export EDA_VIA_CLEARANCE_MM=0.2


```

### 强电/弱电安全间距规则

在仓库根目录复制示例配置，或通过 `EDA_RULES_FILE` 指向任意配置文件：

```bash
cp rules.example.json rules.json

# 可选：不从当前工作目录读取 rules.json
export EDA_RULES_FILE='/path/to/rules.json'
```

`rules.json` 中的强电/弱电配置示例（与 `rules.example.json` 中的默认模式一致）：

```json
{
  "highLowVoltage": {
    "enabled": true,
    "clearanceMm": 2.54,
    "layerMode": "projected",
    "highVoltageNetPatterns": [
      "*220V*", "AC_L*", "AC_N*", "L_IN*", "*_L_IN",
      "HV*", "*_HV", "*HIGH_VOLTAGE*"
    ],
    "lowVoltageNetPatterns": [
      "3V3", "+3V3", "*_3V3",
      "3.3V", "+3.3V", "*_3.3V",
      "5V", "+5V", "*_5V",
      "VCC*", "VDD*", "*GND*",
      "SDA*", "*_SDA", "SCL*", "*_SCL",
      "TX*", "*_TX", "RX*", "*_RX"
    ],
    "excludedDesignatorPatterns": ["OK*", "OPTO*", "T1", "Y*"],
    "excludedComponentPatterns": [
      "*optocoupler*", "*transformer*", "*relay*"
    ]
  }
}
```

规则说明：

- 网络模式和排除模式均不区分大小写，按完整字符串匹配，支持 `*` 和 `?`；例如 `5V` 不会匹配 `25V`。
- 规则文件只接受 `ignore` 和 `highLowVoltage` 两个顶层键；未知顶层键、未知忽略规则键或未知 `highLowVoltage` 键会直接报错，避免拼写错误静默回退默认值。检测产物顶层的 `rules` 字段会回显实际生效的 `ignore` 配置和 `highLowVoltage` 配置。
- 同一网络若同时匹配强电和弱电规则，强电规则优先，避免把高压侧地误判为弱电地。
- 未配置 `highLowVoltage` 时默认启用 `2.54mm` 阈值；设置 `"enabled": false` 可关闭该规则。
- `clearanceMm` 必须大于 `0` 且不超过 `100`，默认 `2.54`。
- 内置默认的 `excludedDesignatorPatterns` 和 `excludedComponentPatterns` 均为空；配置示例中的 `OK*`、`T1` 等隔离器件模式需要按实际工程显式启用，不会自动套用。
- `layerMode` 支持 `projected` 和 `same-layer`，默认 `projected`。`projected` 将受支持对象的所有铜层投影到同一平面，适合作保守安规筛查；`same-layer` 只比较共享铜层的对象，可减少跨层交叉造成的误报。
- `same-layer` 按 EasyEDA Pro 图层 ID 比较顶层 `1`、底层 `2` 和内层 `15-44`；`MULTI=12` 通孔焊盘和所有过孔按全铜层保守处理。当前没有读取盲埋孔的起止层跨度，因此盲埋孔也按全铜层比较，不会缩小到实际跨度。
- `excludedDesignatorPatterns` 按带位号归属的焊盘排除，`excludedComponentPatterns` 按器件名称排除；没有位号归属的走线和过孔不会被位号规则排除。连接器等跨隔离边界器件建议只排除确认属于隔离边界的特定位号，避免掩盖真实违规。
- 当前覆盖直线 Track 线段、铜弧、普通焊盘（`RECT`、`ELLIPSE`、`OVAL`、`NGON`，圆角矩形/正多边形按上述规则处理）、过孔、实际覆铜 `Poured`（含实心与网格模式）以及铜层 `pcb_PrimitiveFill`；不包含 `POLYGON` 复杂焊盘和特殊焊盘的分层外形。问题证据中的 `layerAware` 和 `layerMode` 会明确记录本次使用的图层比较方式，且始终 `prototypeAllowed=false`。
- 底层仍计算全部违规对象对；输出按强电/弱电网络对聚合，每条问题保留最危险间距、`violationCount`、`overlappingPairCount` 和最多 10 个 `worstObjectPairs`，其余对象对数量记录在 `omittedPairCount`，避免真实强电板产生数千条重复问题。
- 报告中的 `highLowVoltageGroupCount` 是应用 `ignore` 前的网络对聚合数，`highLowVoltageDiagnostics` 是应用 `ignore` 后实际保留的问题数；`highLowVoltageViolatingPairs` 和 `highLowVoltageOverlappingPairs` 分别表示底层违规对象对总数和其中二维铜体重叠对数（`same-layer` 下只包含共享层对象）。`highLowVoltageLayerSkippedPairs` 表示 `same-layer` 模式下距离阈值内但因不共享铜层而跳过的候选对，`highLowVoltageUnsupportedObjects` 表示缺少可用形状或形状不受支持的对象数。
- `Poured` 通过关联的 `pourPrimitiveId -> net` 映射参与检测；报告中的 `highLowVoltagePourCheck` 和 `highLowVoltagePrimitiveFillCheck` 在检测完成后为 `included`、禁用时为 `disabled`、尚未执行时为 `pending`。没有 `pourPrimitiveId` 映射的内电层覆铜会记入 `unmappedPouredCount`，并在 `highLowVoltagePourSkipReason` 中说明。网格 `Poured` 子区域计入 `pouredGridFillCount`；`pcb_PrimitiveFill` 铜层填充计入 `primitiveFillCount`，无法解析的铜层填充计入 `primitiveFillUnsupportedCount`。
- 该规则计算的是铜边间距/二维电气间隙，不等同于认证级 creepage 或安规认证结论；最终量产前仍需按适用标准人工复核。

### 自动生成强电/弱电基准板

不需要手动画板。`scripts/safety_reference_runner.py` 会把现有 `.eprj3/.epro2` 复制到临时目录，打开隐藏 headless 会话，通过 EasyEDA API 自动加入以下已知几何，再分别执行 `projected` 和 `same-layer` 检测：

- 同层走线铜边间距 `1.0mm`（应报错）、`2.5mm`（应报错）、`2.6mm`（应通过）；
- 顶层与底层交叉，用于验证跨层跳过；
- `MULTI=12` 通孔焊盘和普通过孔；
- 圆角矩形焊盘（`round=50`）；
- 90° 铜弧与 1.0mm 间距弱电走线；
- 板框内真实创建并重建的低电覆铜；
- 固定网络对聚合、最危险间距、重叠对象对和跨层跳过数量。
- 间距断言保留 `0.01mm` 容差，以适应 EDA 对注入坐标的网格吸附。
- 增加 `--visual-evidence` 后，会在关闭会话前选出最危险的强电/弱电问题，调用 `visual_capture` 生成红蓝对象高亮、间距标尺和“禁止打样”横幅的真实 EDA 截图。

当前安装版 EasyEDA Pro 的 `pcb_PrimitivePad.create` 无法创建独立 `NGON` 焊盘，会在 API 内部报错；自动基准板因此暂不注入 `NGON` 实体。对已有 `NGON` 焊盘的检测由 `safety_clearance` 单元测试覆盖。

先做不启动 EDA 的计划预览：

```bash
python3 scripts/safety_reference_runner.py \
  '/path/to/project.eprj3' \
  --dry-run
```

自动生成并执行检测：

```bash
python3 -u scripts/safety_reference_runner.py \
  '/path/to/project.epro2' \
  --visual-evidence \
  --timeout 300
```

脚本只修改临时副本，运行前后会校验源工程快照；结束后关闭 headless 会话并清理副本。如需保留生成的临时 `.eprj3`，增加 `--keep-workspace`。报告写入：

```text
build/safety-reference-report/safety-reference-report.json
build/safety-reference-report/safety-reference-report.md
build/safety-reference-report/safety-evidence-projected.png
build/safety-reference-report/safety-evidence-same-layer.png
```

如需生成一块可反复用于 Studio 演示的安全问题板，可增加 `--export-project`
指定新的导出目录。脚本会通过 EDA API 保存注入后的 PCB，再把完整 `.eprj3`
工程复制到该目录，并在结果 JSON 的 `exportedProject` 字段打印可粘贴到 Studio
的工程路径。导出目录内的 `.eprj3` 索引会改成与目录同名，因此路径可预测：

```bash
python3 -u scripts/safety_reference_runner.py \
  '/path/to/project.epro2' \
  --export-project '/mnt/c/Users/23012/Desktop/EDA_FIXER_强弱电安全演示板' \
  --timeout 300
```

导出目录必须尚不存在；该操作不会修改原始工程。

### 自动生成八层板与真实检测验证

`scripts/eight_layer_stackup.py` 负责把 EasyEDA Pro `.epcb2` 的物理叠层补丁为 8 层铜、7 层介质；`scripts/eight_layer_board_runner.py` 会使用源工程临时副本生成八层板、注入确定性测试走线、调用真实 EDA 检测并验证结果。源工程始终保持只读。

生成后的叠层包含：

- 铜层顺序：`Top(1) -> Inner1(15) -> Inner2(16) -> Inner3(17) -> Inner4(18) -> Inner5(19) -> Inner6(20) -> Bottom(2)`；
- 介质层 ID：`361..367`；
- 21 条 `LAYER_PHYS` 记录，标称总厚度约 `1.60mm`（`62.993mil`）；
- 修改工程内所有 PCB 文档，并校验保存后仍保持八层顺序，防止 EDA 回写时退化。

测试几何共 24 条走线、12 个强电/弱电网络对：

- 每个铜层各 1 组同层间距，铜边间距 `1.00mm`，规则阈值 `2.54mm`；
- `Top/Bottom`、`Inner1/Inner6`、`Inner2/Inner5`、`Inner3/Inner4` 各 1 组垂直交叉的跨层投影；
- `projected` 预期 `12` 组违规，其中 `4` 组为重叠对象对；
- `same-layer` 预期 `8` 组违规，跳过 `4` 组跨层对象对，且全部 8 个铜层 ID 都出现在检测证据中；
- 所有问题保持 `policy.level=refuse`、`prototypeAllowed=false`。

先执行不启动 EDA 的规划检查：

~~~bash
python3 scripts/eight_layer_board_runner.py '/path/to/project.eprj3' --dry-run
~~~

执行真实 headless EDA 验证并导出八层工程：

~~~bash
python3 -u scripts/eight_layer_board_runner.py '/path/to/project.eprj3' --timeout 300 --export-project '/new/path/EDA_FIXER_8Layer'
~~~

脚本复制临时工程，完成叠层补丁、打开 headless 会话、注入 24 条走线、依次运行 `projected` 和 `same-layer` 检测、保存并关闭会话，再检查源工程快照未变化且保存后的 PCB 仍保持八层。报告与检测产物写入：

~~~text
build/eight-layer-report/eight-layer-report.json
build/eight-layer-report/eight-layer-report.md
build/eight-layer-report/eight-layer-detection-projected.json
build/eight-layer-report/eight-layer-detection-same-layer.json
~~~

`--export-project` 的目标目录必须尚不存在，导出索引会重命名为与目录同名。八层板是可重复生成的检测夹具：不注入盲孔/埋孔跨度，叠层参数用于二维图层与间距验证，不代表认证级叠层、爬电距离或安规签核结论。

### Web 只读检测

Web 控制台的“仅检测（只读）”入口和 `/studio` 都只执行 `context` 与
`detect`（多 PCB 由 `detect_all.py` 逐个检测并合并），不创建快照、不修改
工程，适用于 `.eprj3`、`.epro2` 等工程检查。Studio 页面只是消费检测结果，
不在前端复制安全距离、策略分级或指纹业务逻辑。

“开始检查”仍会创建快照并生成审批计划。

### PCB 数据限制

- 只有存在单一闭合板框时才执行铜到板边检查；检查对象包括 Track、铜弧、焊盘、过孔、`Poured`（实心与网格）和铜层 `pcb_PrimitiveFill`。覆铜按 5mil 步长离散并附加 3mil 采样余量；网格覆铜同时附加网格线宽的一半半径，避免采样漏报。
- 多个独立 Layer 11 轮廓暂不自动合并，页面会明确标记板边检查已跳过。
- 盲埋孔与铜层的重叠关系暂时需要人工确认。
- 强电/弱电间距 v1 不包含 `POLYGON` 复杂焊盘和特殊焊盘的分层外形；铜弧采用保守胶囊链近似且不支持 0°/±360° 整圆；部分圆角 `RECT` 使用外接切线多边形保守近似，`NGON` 按同直径外接圆保守处理。
- 覆铜边界直接解析 `L / ARC / CARC / C / R / CIRCLE` 源命令，并对曲线按 2mil 步长采样；当前安装版返回的覆铜源坐标按 PCB mil 的 1/10 存储，转换时统一乘以 `10` 且不额外翻转 Y。`R` 源命令仅支持未旋转矩形，`y` 为上边界并向负 Y 延伸。实心覆铜证据质量标记为 `sampled-2d-copper-edge`，网格覆铜和 `pcb_PrimitiveFill` 网格模式标记为保守近似，不等同于精确曲线边界。没有覆铜边框映射的内电层覆铜仍可参与板边检查，但无法关联网络，会跳过强电/弱电比较并计数。
- 强电/弱电间距也不做三维层叠、板材 CTI 或认证级 creepage 计算；`same-layer` 和所有过孔全层回退策略都不是过孔跨度、层间介质和表面爬电路径的认证级分析。

## 自动化测试

构建后运行：

```bash
ctest --test-dir build --output-on-failure
```

当前工作副本完整 `ctest` 为 57 项。

当前测试覆盖策略门禁、强电/弱电网络分类与铜边几何、网络影响分类、文件工程快照与恢复、自适应熔断、事务回滚与 DRC 缩减识别、Web 中文映射、模型配置、检测合并、元件元数据、规则与器件语义、决策校验、Agent 上下文/计划/复盘/多模态视觉，以及变异、修复和回滚评测契约：

- `safety_clearance`：验证强/弱电网匹配、`5V`/`25V` 边界、2.54mm 阈值、直线/铜弧/过孔/旋转与圆角矩形焊盘/椭圆焊盘/正多边形焊盘及缺失边数回退/实心与网格覆铜/`pcb_PrimitiveFill`/孔洞距离、隔离器件排除、配置校验与未知键拒绝、生效配置回显、`projected/same-layer` 图层比较，以及按网络对聚合、Top-N 截断和告警排序；
- `safety_reference_contract`：验证自动基准板的网络、几何数量、模式预期和报告判定逻辑；
- `eight_layer_contract`：验证 4→8 层 `.epcb2` 补丁、无末尾换行兼容、幂等性、8+4 测试几何、两种模式判定、导出和保存后叠层检查；
- `detect_all_headless_contract`：验证 WSL 工程临时复制、headless 会话创建与销毁、pinned 会话兼容和 `/mnt/c` 免复制路径；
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
- `studio_contract`：验证 Studio 路由、CSRF、只读检测调用、异步任务/取消/刷新恢复、问题归组、工程隔离证据查询、展示模式、学术封面/图标、历史回放标记和禁止直接写入契约；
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

## 多模型计划对比

复制模型配置模板：

```bash
cp models.example.json models.json
```

每个模型通过 OpenAI-compatible 的 `/chat/completions` 接口调用，API Key 只从环境变量读取。

查看已配置模型：

```bash
./build/propose --list-models
```

将同一请求交给全部模型生成并校验计划：

```bash
./build/propose --session SESSION --project-id PROJECT --schematic CLI_test --page P1 --designator U1 --request "将 Value 设置为 10K" --compare-all
```

`propose` 只生成和验证计划，不提供工程写入模式，传入 `--apply` 会直接报错。
模型不能绕过策略白名单、审批、快照、`safe_run` 和回滚。Web 控制台也提供
“多模型修复计划对比”面板。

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

## Windows 桌面 Studio

Studio 可以脱离浏览器地址栏运行。桌面启动器由以下文件组成：

- `desktop/studio.ps1`：检查或启动 WSL 中的 Studio 服务，等待 `/api/health`，再用 Edge/Chrome `--app` 打开 1600×980 独立窗口；
- `desktop/Studio.cmd`：双击启动入口；
- `desktop/Studio-Replay.cmd`：自动选择最新成功检测任务并打开历史真实回放；
- `desktop/Studio-Stop.cmd`：停止 WSL 后台服务；
- `desktop/install_windows_launcher.ps1`：安装桌面文件夹与两个快捷方式；
- `desktop/EDA-AI-Fixer.ico`：Windows 桌面与窗口图标。

安装桌面快捷方式：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$(wslpath -w desktop/install_windows_launcher.ps1)"
```

安装后在 Windows 桌面得到：

- `EDA AI Fixer Studio`：打开 `/studio?demo=1`；
- `EDA AI Fixer Studio Replay`：查询本机最新成功检测任务后打开 `/studio?demo=1&replayJob=<jobId>`；
- `EDA AI Fixer Studio` 文件夹：包含 PowerShell/CMD 启动器和图标。

也可以从 WSL 直接调用：

```bash
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$(wslpath -w desktop/studio.ps1)"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$(wslpath -w desktop/studio.ps1)" -Replay
./web/stop.sh
```

桌面入口默认使用 Windows 侧的 `EDA_WEB_PORT` 和 `EDA_WEB_TOKEN`。如果自定义端口或启用 token，请保证 Windows 与 WSL 环境一致；也可以先用带 `token` 的 URL 在浏览器建立 Cookie。当前入口依赖 Edge/Chrome 的 `--app` 模式，不是签名 `.exe` 安装包。

## Studio 学术展示模式与真实回放

### 学术展示模式

桌面入口默认打开 `/studio?demo=1`。普通 `/studio` 仍保留原有只读工作台；`?demo=1` 只增加展示层，不改变检测、证据和任务 API。

- 视觉采用暖白纸面、深海军蓝、低饱和青绿和酒红警示，标题使用衬线字体，面向论文/研究报告式展示；
- 封面图：`web/studio-cover.svg`，展示 PCB 铜边间距、HV/LV 对象、规则边界与证据链；
- 图标：`web/studio-icon.svg`，并转换为 `desktop/EDA-AI-Fixer.ico`；
- 展示层包括任务进度环、阶段轨道（排队/启动/PCB 检测/合并/完成）、方法边界、验证流程和全屏按钮；
- 页面中的实时指标和问题列表仍来自真实检测任务；封面和图表明确标为概念示意，不代表具体工程实测数据；
- `web/studio.html` 仍是只读页面，不调用写入、审批或修复接口。

### 历史真实运行回放

完整安全演示板检测通常需要数分钟。展示模式支持回放本机已经成功的真实任务：

```text
http://127.0.0.1:8787/studio?demo=1&replayJob=<jobId>
```

回放不会伪造结果：

- 只读取 `GET /api/detect/jobs?jobId=...`；
- 只接受 `status=succeeded` 的检测任务；
- 复用 Studio 已有的任务恢复和结果渲染链路；
- 页面明确显示 `REAL RUN REPLAY` 和“历史真实运行回放”；
- 数据依赖本机 `runs/.jobs/jobs.sqlite3`，该运行数据库不会提交到 Git。

生成一条可回放的真实任务（只读项目）：

```bash
python3 scripts/verify_detect_job.py --project /path/to/board.eprj3 --timeout 900
python3 scripts/latest_detect_job.py
```

`scripts/latest_detect_job.py` 支持 `--jobs-root` 和 `--kind`，默认查找 `runs/.jobs/jobs.sqlite3` 中最新的 `detect` 成功任务。`Studio-Replay.cmd` 和桌面 Replay 快捷方式会自动调用这个脚本。

## 展示资源与访问控制

- `/studio-cover.svg` 和 `/studio-icon.svg` 由本地 Web 服务提供，不依赖外部 CDN 或网络图片。
- 启用 `EDA_WEB_TOKEN` 时，这两个资源与 `/studio` 使用同一认证检查。
- 首次带 token 访问 `/studio` 时，重定向会保留 `project`、`schematic`、`page`、`autostart`、`demo` 和 `replayJob` 参数；不会把 token 带入重定向地址。
- 封面和图标都是项目内原创 SVG；Windows `.ico` 由同一图标渲染生成，不含第三方素材。
