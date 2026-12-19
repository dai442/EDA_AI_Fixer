# Studio 与桌面入口

> 主入口见 [README](../README.md)。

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
持久化异步检测接口 `POST /api/detect/jobs`，遍历全部 PCB 并展示强电/弱电安全间距、“禁止自动放行”工程筛查结论、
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

浏览器出于安全限制，拖入的文件对象只暴露文件名，不能直接读取完整本地路径。Studio 在只得到文件名时会调用只读接口 `POST /api/studio/resolve-drop`，只在仓库 `build/`、Windows 桌面工程目录以及 `EDA_STUDIO_DROP_ROOTS` 指定的 WSL 目录中，按文件名、大小和工程完整性做唯一匹配；`.eprj3` 索引只有同目录存在 `pcb/` 或 `sch/` 时才视为有效工程。唯一匹配会自动填写完整路径并开始检测；无匹配或存在多个完整同名工程时会提示粘贴完整 WSL 路径，不执行猜测。拖入整个工程文件夹时按目录名解析内部索引。可选桌面宿主仍可通过 `window.studioBridge.getPathForFile(file)` 直接提供真实路径。对于位于 WSL 文件系统的工程，`detect_all.py` 会在打开 headless EasyEDA 会话前自动复制到 Windows 临时目录，检测结束后关闭会话并清理副本，避免 EasyEDA/CMD 无法打开 UNC 路径；`/mnt/c` 下的 `.eprj3` 工程不会重复复制，`.epro2` 归档则会先在 Windows 临时目录转换为临时 `.eprj3` 再交给 headless 会话。整个 Studio 页面都接受文件拖放并阻止浏览器默认打开本地文件，拖动时会显示全屏“松开即可导入工程”提示。

问题详情提供“AI 安全研判”只读面板，可选择 `models.json` 中配置的模型，缺失密钥时可在当前电脑的“本地密钥”弹窗中填写。AI 通过 `/api/decide` 结合检测任务上下文生成风险解释、候选修复策略、风险排序和人工确认点；AI 不参与确定性检测判定，也不会执行工程写入。

完整的控制台也会在工具栏提供“Studio 可视化体检”入口。

演示时可生成一键自动检测链接（工程路径需要做 URL 编码）：

```text
http://localhost:8787/studio?project=%2Fpath%2Fto%2Fproject.epro2&autostart=1
```

Studio 当前仍只负责只读体检、证据展示和 AI 安全研判。任何写入仍必须回到完整控制台或 CLI，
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

---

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

---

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

---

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

---

## 展示资源与访问控制

- `/studio-cover.svg` 和 `/studio-icon.svg` 由本地 Web 服务提供，不依赖外部 CDN 或网络图片。
- 启用 `EDA_WEB_TOKEN` 时，这两个资源与 `/studio` 使用同一认证检查。
- 首次带 token 访问 `/studio` 时，重定向会保留 `project`、`schematic`、`page`、`autostart`、`demo` 和 `replayJob` 参数；不会把 token 带入重定向地址。
- 封面和图标都是项目内原创 SVG；Windows `.ico` 由同一图标渲染生成，不含第三方素材。
