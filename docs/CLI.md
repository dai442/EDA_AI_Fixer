# 命令行与配置

> 主入口见 [README](../README.md)。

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

---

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

---

### 1. 打开工程并获取会话

```bash
"$EDA_CLI" open --path '/path/to/project/project.eprj3' | cat
```

后续命令需要返回的 `sessionId`，以及工程、原理图和图页名称。

---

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

---

### 3. 生成分级计划

```bash
./build/eda-fixer plan \
  --input /tmp/eda-detect.json \
  > /tmp/eda-plan.json
```

电气问题会返回 `awaiting_approval`，不会被自动执行。

---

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

---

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

---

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

---

### 6. 创建快照

```bash
./build/eda-fixer snapshot create \
  --project '/path/to/project' \
  --target '/path/to/project-snapshot'
```

---

### 7. 比较差异

```bash
./build/eda-fixer snapshot compare \
  --project '/path/to/project' \
  --root '/path/to/project-snapshot'
```

---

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

---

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

### 本地模型密钥

Studio 不内置任何 API Key。首次使用“AI 安全研判”时，在模型下拉框旁点击“本地密钥”，输入当前使用者自己的密钥。密钥只写入当前电脑仓库根目录的 `.env.local`（权限 `600`，已被 `.gitignore` 忽略），保存后当前服务立即生效，桌面 Studio 下次启动也会自动加载 `.env` 和 `.env.local`。

后端只允许写入 `models.json` 中声明过的 `apiKeyEnv`，不会把密钥返回给页面或写入日志。可以在同一弹窗中清除本机密钥；不要把真实密钥发送到聊天、写进源码或提交到 Git。

---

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

---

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
