[![CI](https://github.com/dai442/EDA_AI_Fixer/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/dai442/EDA_AI_Fixer/actions/workflows/ci.yml)

# EDA_AI_Fixer

> **嘉立创比赛作品，禁止抄袭。**

可验证、可回滚的嘉立创 EDA DRC/ERC 分级修复 Agent。

EDA_AI_Fixer 是一个面向嘉立创 EDA Pro 工程的安全型修复原型。大模型只提出
结构化计划；确定性的 C++ 工具负责规则判定、人工审批、执行、回读验证和失败回滚。
项目优先保证“什么时候不能改”，再处理能够证明安全的修改。

> 当前版本是阶段性原型。AI 不能直接改写 `.eprj3`、`.esch2` 或画布数据，
> 也不承诺自动修复所有 DRC/ERC 问题。

## 项目定位与安全边界

- **AI 只建议，不执行**：模型输出带目标和动作的结构化计划，不参与确定性检测结论，
  也无权批准或写入工程。
- **唯一写入链路**：真实修改必须依次经过 `plan -> approve -> safe_run -> apply_plan`。
  `apply_plan` 是默认构建中唯一调用组件更新与持久化 API 的可执行程序。
- **失败可恢复**：审批绑定快照、计划、DRC 指纹和有效期；执行前后校验工程指纹与网表，
  失败、回归或中断时恢复运行前快照。
- **工程筛查不是认证签核**：当前强电/弱电间距检查属于 L2 工程筛查，界面使用
  “禁止自动放行”，不能表述为认证级 clearance/creepage 结论，不等同于认证级制造签核。
  只有经过完整性验证和独立评审的 L3 规则包才允许使用“禁止打样”。
- **范围明确**：八层板验证不包含盲孔、埋孔跨度分析；复杂语义检查只提供建议，
  不会静默增删器件。

## 核心能力

| 模块 | 能力 |
| --- | --- |
| 工程上下文 | 通过官方 CLI 打开 `.eprj3`，解析 session、project、schematic、page |
| 检测 | 原生 DRC、全工程 PCB 遍历、网表语义、孤立器件、缺失去耦和 PCB 几何检查 |
| 强电/弱电间距 | 可配置网络规则，支持 `projected` / `same-layer` 铜边二维间距并聚合网络对 |
| 风险策略 | `auto / confirm / suggest / refuse` 四级分类，Refuse 问题禁止自动放行 |
| 修复动作 | `connect_pin`、`set_no_connect`、`set_property(Value)`、`rename_designator`、`remove_dangling_wire` |
| 事务执行 | 基线校验、事务日志、原生 DRC/属性回读、网表门禁、指纹校验和自动回滚 |
| 快照与恢复 | 完整工程复制、SHA-256 清单、差异比较、rescue 备份和完整性校验 |
| 多轮运行 | `fix`、`run`、`resume` 支持持久化轮次、自动动作和最多 3 轮推进 |
| Studio | 只读体检、异步任务、整页拖放、视觉证据、AI 安全研判和历史真实回放 |
| AI 集成 | OpenAI-compatible `/chat/completions`，支持多模型计划对比和本机密钥 |
| 工程隔离 | SQLite 后台任务、跨进程工程锁、孤儿任务回收和取消 |
| 验证体系 | CTest、Python 契约测试、控制面/真实工程变异测试和修复回滚评测 |

## 快速开始

### 1. 构建

推荐环境：Ubuntu / WSL2、CMake 3.20+、支持 C++17 的 GCC，以及可用的嘉立创 EDA Pro CLI。

```bash
sudo apt update
sudo apt install -y build-essential cmake libssl-dev

cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j"$(nproc)"
```

主要产物位于 `build/`，统一入口为 `build/eda-fixer`。常用子程序包括
`detect`、`plan`、`approve`、`apply_plan`、`safe_run`、`snapshot` 和 `propose`。

### 2. 启动本地 Studio

```bash
bash web/start.sh
```

浏览器访问：

```text
http://127.0.0.1:8787/studio
http://127.0.0.1:8787/studio?demo=1
http://localhost:8787/studio?project=%2Fpath%2Fto%2Fproject.epro2&autostart=1
```

停止服务：

```bash
bash web/stop.sh
```

Windows 桌面入口位于 `desktop/`，会启动或复用 WSL 服务，并通过 Edge/Chrome 的
`--app` 模式打开独立窗口。具体说明见 [docs/STUDIO.md](docs/STUDIO.md)。

### 3. 一条命令修复

默认只做检测、生成计划和快照，不执行工程写入：

```bash
./build/eda-fixer fix \
  --project '/path/to/project/project.eprj3' \
  --schematic 'Schematic1' \
  --page 'P1' \
  --runs-root runs
```

增加 `--apply` 后，程序会执行策略允许的自动动作，交互确认需要审批的问题，
随后完成 DRC、网表和持久化验证；失败或收到中断信号时恢复运行前快照：

```bash
./build/eda-fixer fix \
  --project '/path/to/project/project.eprj3' \
  --schematic 'Schematic1' \
  --page 'P1' \
  --runs-root runs \
  --apply
```

查看最近一次运行状态：

```bash
./build/eda-fixer fix --status
```

更完整的逐阶段 API、`run/resume`、快照和恢复命令见 [docs/CLI.md](docs/CLI.md)。

## Studio 工作流

Studio 是本地只读体检界面，不复制安全执行逻辑，也不直接修改工程文件。

1. **输入工程**：可以粘贴 WSL 工程路径，也可以把工程文件、索引或文件夹拖入页面。
2. **异步检测**：页面提交到 `POST /api/detect/jobs`，任务状态保存在
   `<runsRoot>/.jobs/`。`jobId` 会写入 `sessionStorage`，刷新后继续查询真实进度。
3. **整页拖放**：浏览器通常只暴露文件名。Studio 调用只读接口
   `POST /api/studio/resolve-drop`，仅在 `build/`、Windows 桌面工程目录和
   `EDA_STUDIO_DROP_ROOTS` 指定目录中按名称、大小与工程完整性做唯一匹配；无法唯一
   确定时要求粘贴完整路径，不做猜测。可选宿主可通过
   `window.studioBridge.getPathForFile(file)` 提供真实路径。
4. **跨系统与 `.epro2`**：位于 WSL 文件系统的工程会先复制到 Windows 临时目录再打开
   headless 会话；`.epro2` 会先在临时目录转换为临时 `.eprj3`。会话结束后关闭并清理副本。
5. **证据与 AI 研判**：检测结果包含原生 DRC、语义问题、视觉证据和风险分组。
   “AI 安全研判”通过 `/api/decide` 生成解释、候选策略和人工确认点，但不改变检测判定，
   也不能执行写入。
6. **本机密钥**：模型密钥不会写入仓库。可在 Studio 的“本地密钥”弹窗中保存到当前电脑
   根目录 `.env.local`（权限 `600`），该文件已被 `.gitignore` 忽略，服务重启后仍会加载。
7. **展示模式与回放**：`?demo=1` 提供学术展示层；桌面 Replay 快捷方式查询本机最新成功
   检测任务并打开 `?demo=1&replayJob=<jobId>`。空任务数据库不会生成虚构回放。
8. **视觉规范**：普通模式和展示模式统一使用蓝白主题，主色为 `#2563eb`；
   `refuse`、禁止自动放行和阻止执行状态统一使用橙色 `#d97706`。

Studio 的接口、拖放规则、历史回放、截图证据和安全访问控制见
[docs/STUDIO.md](docs/STUDIO.md)。

## 规则与模型配置

### 电气与 PCB 规则

```bash
cp rules.example.json rules.json

# 可选：指定配置文件，不读取当前工作目录下的 rules.json
export EDA_RULES_FILE='/path/to/rules.json'

# 去耦距离，默认 5mm，可配置 5-10mm
export EDA_DECOUPLING_RADIUS_MM=5

# Via/覆铜/板边检查间距，默认 0.2mm，可配置 0.05-1mm
export EDA_VIA_CLEARANCE_MM=0.2
```

强电/弱电检查默认阈值为 `2.54mm`，默认图层模式为 `projected`，支持按铜层比较的
`same-layer`。网络角色由 `rules.json` 中的通配符配置决定，光耦、变压器、继电器、
Y 电容和连接器等隔离器件可按位号或器件名排除。几何实现、参数和验证边界见
[docs/RULES.md](docs/RULES.md)。

### 模型

```bash
cp models.example.json models.json
./build/propose --list-models
```

模型通过 OpenAI-compatible `/chat/completions` 接口调用，API Key 只从环境变量或
本机 `.env.local` 读取，不得写入源码或提交仓库。`propose --compare-all` 可让同一请求
经过多个模型生成并校验计划，但模型仍不能绕过策略、审批、快照、`safe_run` 和回滚。

当前示例配置包含 DeepSeek 模型和 `local-openai` 兼容入口；真实工程验证以 DeepSeek
为主，其他提供方需使用者自行配置并验证。

## 安全执行链路

```text
工程 -> 检测 -> 风险分级 -> 结构化计划 -> 人工审批 -> 事务执行 -> 回读验证
                                               |
                                    失败 / 回归 / 中断
                                               v
                                          快照恢复
```

- `detect` 读取工程和设置上下文；默认检测流程不修改工程。
- `plan` 只生成白名单内的结构化动作，并保留证据、影响范围和风险等级。
- `approve` 绑定计划哈希、快照哈希、DRC 指纹和过期时间；篡改计划会使审批失效。
- `safe_run` 在工程锁内校验基线，调用 `apply_plan`，随后检查 DRC、网表和持久化结果。
- 失败时依据事务日志与快照恢复；`fix --rollback` 支持 `--expect-fingerprint`，
  不确定结果时拒绝覆盖后续修改。
- `propose`、`set_value` 和 `rename_designator` 只做只读预检，传入写入参数会被明确拒绝。

后台任务、事务恢复、工程锁和桌面入口的技术细节见
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## 测试与验证

完整 CTest：

```bash
cmake --build build -j"$(nproc)"
ctest --test-dir build --output-on-failure
```

关键 Python 契约测试：

```bash
python3 tests/test_studio_contract.py
python3 tests/test_studio_academic_contract.py
python3 tests/test_detect_all_headless_contract.py
```

当前验证结果摘要：

- 完整 CTest 为 59 项；Studio 蓝白主题与橙色禁止状态的定向契约测试通过。
- 变异测试覆盖控制面 16 个对抗用例，以及 `.eprj3/.epro2` 副本 5 类结构变异。
- 真实 `.epro2` 工作副本修复评测中，5 个变异里 2 个修复成功、1 个规划拦截、
  1 个策略拒绝、1 个因网表变化安全回滚；修复尝试成功率为 66.7%。
- 强电/弱电只读验证中，`projected` 将 2370 个对象对聚合为 24 条网络对问题；
  `same-layer` 跳过 267 个跨层候选对，将 2121 个同层违规对象对聚合为 20 条问题。
- 当前工业基线中的 2 个 measured 条目来自同一可调数控电源源工程族，不能视为
  2 块独立板型。见 [validation/industrial-baseline.md](validation/industrial-baseline.md)。

测试命令、报告格式、变异脚本和修复评测方法见 [docs/TESTING.md](docs/TESTING.md)。

## 当前限制

- 本项目是安全修复原型，不是认证级制造签核平台。强电/弱电铜边间距是二维工程筛查，
  不能用二维结果代替完整电气间隙、爬电距离或安规认证。
- 自动执行范围仅包括 `connect_pin`、`set_no_connect`、`set_property(Value)`、
  `rename_designator` 和定向 `remove_dangling_wire`；其他问题只作为人工建议。
- 去耦缺失和孤立器件属于启发式诊断，只给建议，不自动增删器件。
- 特殊焊盘目前按基础 `getState_Pad` 外形计算，`POLYGON` 复杂焊盘不参与；
  八层板检查不包含盲孔和埋孔跨度。
- Studio 依赖本机 EasyEDA、WSL 和 Windows 临时目录；历史回放必须已有成功任务数据库。
- Windows 桌面入口使用 Edge/Chrome `--app` 模式，不是签名的独立 `.exe` 安装包。
- 工程锁是本机文件锁，不是分布式锁；外部程序仍可能在锁外修改工程，最终依靠指纹冲突检查拦截。
- Function Calling 虽按 OpenAI-compatible 协议配置，但真实工程验证目前以 DeepSeek 为主，
  其他提供方的兼容性需自行验证。

## 文档导航

| 文档 | 内容 |
| --- | --- |
| [docs/CLI.md](docs/CLI.md) | 命令行流程、逐阶段 API、LLM、多模型、环境变量 |
| [docs/STUDIO.md](docs/STUDIO.md) | Studio、拖放、异步任务、AI 研判、回放、桌面入口与访问控制 |
| [docs/RULES.md](docs/RULES.md) | 语义门禁、规则配置、强电/弱电几何、参考板与 PCB 数据限制 |
| [docs/TESTING.md](docs/TESTING.md) | 自动化测试、变异测试、修复评测与已验证场景 |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 安全策略、事务与锁、后台任务、工业边界、限制与路线 |
| [INDUSTRIAL_BOUNDARIES.md](INDUSTRIAL_BOUNDARIES.md) | L1/L2/L3 规则成熟度与对外表述边界 |
| [validation/industrial-baseline.md](validation/industrial-baseline.md) | 工业验证基线摘要 |

## License

MIT
