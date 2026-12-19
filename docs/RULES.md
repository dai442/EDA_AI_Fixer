# 规则、几何与工程语义

> 主入口见 [README](../README.md)。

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
