# PLECS Agent V1（最小可运行 Agent）

自然语言 → LLM 自主选择 MCP 工具 → 真实 PLECS 仿真 → 波形分析 → 结构化回答。

本目录**只新增代码**；`server/mcp_server.py` 仅在 V2 步骤中**追加**了一个新工具
`set_component_parameters`，原有 6 个工具的函数体未做任何修改（详见第 9 节）。

> **MCP 工具现状：16 个。** 本文各节按版本累积书写，
> 每节写的是「当时」的工具数（§11 说 10 个、§13 说 13 个）。
> 当前完整清单与各工具的副作用见 **§15.6**；
> V7.5 新增的通用电路搭建与效率指标见 **§16**。

---

## 0. 仓库位置与 PLECS 版本（V8.1，2026-11-18）

本机同时装了两版 PLECS，代码与模型各在哪、连的是哪一版，一次说清。

| 东西 | 位置 | 备注 |
|---|---|---|
| 本仓库 | `D:\PLECS_AGENT` | 原名 `D:\PLECS\PLECS_AGENT`，随安装目录改名搬了两次；代码不再写死盘根，`AGENT_ROOT` / `RESULTS_DIR` 由 `server/mcp_server.py` 自身位置推导 |
| PLECS 4.7.5 | `D:\PLECS4.7.5` | 旧版安装；`projects\`（用户工程）与 `MODE\`（461 MB 库）仍在此 |
| PLECS 4.8.2 | `D:\PLECS4.8.2` | 新装版本；`components.plecs` 是 `Version "4.8"`（4.7.5 的是 `Version "4.6"`） |
| 工程 `.plecs` | `D:\PLECS4.7.5\projects` | 模型文件头仍是 `Version "4.7"` |
| 空画布模板 | `results\TEST\agent_test1.plecs` | `netlist.DEFAULT_TEMPLATE` 按模块位置推导，不再写死 |

配置项：

| 项 | 值 | 说明 |
|---|---|---|
| MCP 注册 | Cline：`~\.cline\data\settings\cline_mcp_settings.json` 的 `plecs-agent`；Codex：`~\.codex\config.toml` 的 `[mcp_servers.plecs-agent]`（见 0.3.2） | **必须走两参数形式**（`agent\mcp_launcher.py server\mcp_server.py`）；直接跑 `server\mcp_server.py` 时，任何工具里的 `print` 都会污染 stdout，客户端报 `Failed to parse JSONRPC message` |
| RPC 地址 | `http://localhost:1080` | 端口设置按**大版本**分开存在 `HKCU\Software\Plexim\PLECS4.7` / `PLECS4.8`；换端口设环境变量 `PLECS_RPC_PORT`，不改代码 |
| 元件库 | `D:\PLECS4.8.2\components.plecs` → 回退 `D:\PLECS4.7.5\components.plecs` | `PLECS_COMPONENTS` 环境变量可覆盖首选路径 |
| 工程搜索根 | `D:\PLECS4.7.5\projects`、`D:\PLECS4.8.2\projects`、`results\schematics`、`results\TEST` | 不存在的目录自动跳过 |

### 0.1 4.8.2 与 4.7.5 的实测差异

- RPC 方法 **13 个**（4.7.5 是 12 个），**新增 `plecs.getModelTree`**，其余方法签名完全一致；
- 元件库文件：`Name "/Components" / Version "4.6"` → `Name "Components" / Version "4.8"`。
  `symbol_frames.json` 是按 4.7 的 SVG 实测出来的，4.8 若要长期用，需重跑 `symbol_probe` 复测；
- 新增 `lua\` 目录（Lua 脚本支持）；
- `plecs.statistics()` 里的 `version` 为 `[4, 8, 2, ...]`，据此判断当前连的是哪一版。

### 0.2 版本混用禁忌

`.plecs` 文件头是**单向升级**的：用 4.8.2 打开 `Version "4.7"` 的模型并保存，文件会变成
`Version "4.8"`，**4.7.5 再也打不开**。所以：动 4.7 的模型前先复制，验收一律在副本上跑，
原始工程文件不做任何保存。

### 0.3 V8.1 搬家后的验收记录（2026-11-18，全部在 4.8.2 上跑）

| 项 | 结果 |
|---|---|
| MCP 握手（`agent\mcp_launcher.py` 两参数） | 成功，工具 **19 个**全部列出 |
| `plecs_model_status` | 读到 4.8.2 的 9 个模型（8 个库模型），文件名全部指向 `D:\PLECS4.8.2\` |
| `plecs_theory_pi` | `kp_i=0.027646 / ki_i=43.98 / kp_v=0.6283 / ki_v=20.944` |
| `plecs_inspect_schematic` | `D:\PLECS4.7.5\projects\BUCK.plecs`：35 元件 / 20 连线 / 17 类型 |
| `plecs_lint_schematic` | `单相PFC加采集模块_方案A.plecs`：115 元件 / 75 连线 / error 0、warning 22 |
| `plecs_build_topology` | 生成 BUCK 24 V / duty 0.5：10 元件、6 连线、自证 5 项全过 |
| 新生成 BUCK 的 lint | **error 0 / warning 0**（修掉了既有的 R5 斜线，见 0.4） |
| `plecs_open_model` + `simulate_model` | 50 ms → 3933 点；稳态 13.08 V、纹波 2 mV（LC 欠阻尼超调到 23.3 V，物理正确） |
| 方案A 副本 0.5 s 仿真 | 122355 点、**10 个通道**（`Vm_ac` ±33.94 V、`Am1` ±6.58 A、`Vm_dc` 38.4–50.7 V + 7 路 Output）；**原件 mtime/size 未变** |
| 结果落盘 | 全部写进 `D:\PLECS_AGENT\results\`，`D:\PLECS` 没有被重新创建 |

自带测试（`test\`，fake RPC 为主）：

| 用例 | 结果 |
|---|---|
| `v70_readonly_tools_test` | 31/31 通过 |
| `v73_channel_semantics_test` | 75/75 通过 |
| `v74_model_ops_test` | 88/88 通过（缺的夹具 `results\TEST\buck_perf_check.plecs` 已用新生成的干净 BUCK 补上） |
| `v75_circuit_ops_test` | 55/55 通过 |
| `v77_roundtrip_geometry_test` | G1–G5 全过；**G6 无法运行**：它的样例与快照（`buck_perf_check.plecs` / `_bc_regress.plecs`）是 2026-11-13 手工插折点后的历史文件，仓库里已不存在，且其期望折点 `[(460,300),(460,700),(300,700)]` 与现在的生成器输出不同。G6 保护的那个 R5 缺陷已在 0.4 里从**生成器**层面修掉，不再需要手工补点 |
| `v81_migration_test`（新增） | **37/37 通过**（L0 环境 → L1 旧路径 → L2 工具注册 → L3 只读 → L4 图生闸门 → L5 实机）；`--no-live` 为 27/27 + 1 跳过 |
| `v82_codex_mcp_test`（新增） | **16/16 通过**（L0 两侧配置 → L1 注册一致 → L2 Codex 字段 → L3 按 Codex 配置真实握手，19 工具）；`--no-handshake` 不拉子进程 |

#### 0.3.1 搬家/升级后先跑这条

```powershell
cd D:\PLECS_AGENT
$env:PYTHONIOENCODING='utf-8'
python test\v81_migration_test.py            # 默认 auto：PLECS 在跑就跑 L5，否则跳过
python test\v81_migration_test.py --no-live  # 只跑 L0~L4，不需要 PLECS
python test\v81_migration_test.py --live     # L5 不可达算失败（验收用）
```

它替你把这次手工验收固定住了，六层各管一件事：

| 层 | 守什么 | 失败含义 |
|---|---|---|
| L0 环境自洽 | `AGENT_ROOT`/`RESULTS_DIR` 由本文件位置推导 | 有人又把盘符写回代码 |
| L1 旧路径 | 代码与配置里不得出现不带版本号的 `D:\PLECS\...`（`.md` 允许叙述历史，本文件自己豁免） | 漏改的硬编码 |
| L2 工具注册 | 19 个工具全部在册（只增不减） | 工具被删/改名/导入失败 |
| L3 只读 | inspect 与 lint 数出的元件数必须一致，`theory_pi` 与手算一致 | 解析层漂移 |
| L4 图生闸门 | 新生成的 BUCK 必须 `error 0 / warning 0`，且**不得出现 R5** | 0.4 那个斜线缺陷回来了 |
| L5 实机 | open → `simulate(persist="none")` → analyze；`results\latest_simulation.json` 与源模型 mtime+size 前后必须相同 | 实机链路断，或仿真默认落盘把别人的记录覆盖了 |

两条硬规矩写进脚本里了：**仿真一律 `persist="none"`**（V8.1 验收时一次默认落盘就覆盖了 v74 依赖的 6 通道 PFC 记录）、**窗口标题带 `*` 就跳过 L5**（不替你丢未保存的修改）。另外 PLECS 是单文档窗口，L5 载入成功会替换掉当前那个已保存的模型——这是它的副作用，跑之前心里有数就行。


### 0.3.2 同一套服务注册到 Codex（V8.2，2026-11-19）

Cline 读 `cline_mcp_settings.json`，Codex 读 `~\.codex\config.toml` 的
`[mcp_servers.<name>]`。**服务本体一行没改**，移植只做三件事：
换承载配置、补两个超时、把 `autoApprove` 换成 Codex 的审批字段。

**命令行（推荐：写出的 TOML 一定符合当前版本 schema）**

```powershell
codex mcp add plecs-agent `
  --env PLECS_RPC_PORT=1080 `
  --env PYTHONIOENCODING=utf-8 `
  -- D:\Python\python.exe D:\PLECS_AGENT\agent\mcp_launcher.py D:\PLECS_AGENT\server\mcp_server.py
```

`codex mcp add` 只写 `command` / `args` / `env`，超时与 `cwd` 需要手工补：

```toml
[mcp_servers.plecs-agent]
command = 'D:\Python\python.exe'          # TOML 字面量字符串，反斜杠不转义
args = ['D:\PLECS_AGENT\agent\mcp_launcher.py', 'D:\PLECS_AGENT\server\mcp_server.py']
cwd = 'D:\PLECS_AGENT'
startup_timeout_sec = 120.0               # 默认 10 s：冷启动 + 恢复 12 万点记录会超时
tool_timeout_sec = 1800.0                 # 默认 60 s：plecs_tune_pi 一轮可能几分钟

[mcp_servers.plecs-agent.env]
PLECS_RPC_PORT = "1080"
PYTHONIOENCODING = "utf-8"
```

**图形界面（桌面端「插件 → MCP 服务器 → 连接至自定义 MCP」）**

| 字段 | 值 |
|---|---|
| 名称 | `plecs-agent`（决定工具前缀，建议与 Cline 同名） |
| 类型 | `STDIO` |
| 启动命令 | `D:\Python\python.exe` |
| 参数 1 / 2 | `D:\PLECS_AGENT\agent\mcp_launcher.py`、`D:\PLECS_AGENT\server\mcp_server.py` |
| 环境变量 | `PLECS_RPC_PORT=1080`、`PYTHONIOENCODING=utf-8` |

三处**不能照抄 Cline** 的地方：

1. **仍然必须两参数走启动器**。Codex 与 Cline 一样要求 stdout 只有 JSON-RPC 帧，
   直接 `command = python` + `args = [server\mcp_server.py]` 会得到
   `Failed to parse JSONRPC message`——看起来像服务坏了，其实是日志混进了协议流；
2. **超时要放大**（见上面注释）。默认值会让本服务表现为「MCP 服务器启动超时」，
   或整定跑到一半被客户端掐断；
3. `autoApprove` 在 Codex 里没有同名字段，等价物是
   `default_tools_approval_mode`（`prompt` / `approve`）与
   `[mcp_servers.plecs-agent.tools.<tool>] approval_mode = "approve"`。
   写盘的 `plecs_tune_pi` / `plecs_patch_model` 建议保持 `prompt`。

**工具名**：Codex 会按自己的规则给工具加服务器名前缀，与 Cline 的 `plecs-agent__xxx`
不是同一套写法；本文与各测试脚本引用的都是**工具本名**（`simulate_model` 等），不受影响。

**首轮拿不到工具是正常的：Codex 不等，但下一个 step 会补上（2026-11-19 实测）**

注册对了也不代表第一句话就能用工具。Codex 在**每个 step 开头**采集一次工具清单，
采集时服务若还没握手完，就按「可选服务仍在 pending」跳过（日志
`turn:step_context.capture` → `mcp.runtime.resolve_for_step` →
`codex_mcp::connection_manager::tool_catalog: omitting pending optional MCP server`）。

实测这个等待窗口**不到 0.3 s**：用只含 1 个工具、启动前 `sleep N` 的探针服务对照，
`sleep 0` 能搜到，`sleep 0.3 / 0.6 / 1.2` 全部搜到 0 个。所以 `startup_timeout_sec`
只影响「启动失败怎么判」，**不会让第一个 step 多等一秒**。本服务真实启动约 1.5–2 s
（python + mcp SDK + matplotlib + 恢复 12 万点记录），注定错过第一个 step。

好在清单是**逐步刷新**的，第一个 step 只要发生过一次工具调用，第二个 step 再采集就带上了。
同一 turn 里先 `ping -n 3 127.0.0.1`，第二步 `tool_search("plecs")` 立刻返回
`plecs_inspect_schematic / plecs_open_model / plecs_model_status / plecs_lint_schematic /
get_component / plecs_build_topology / plecs_patch_model / set_component_parameters`，
紧接着的 `mcp_tool_call`（`server=plecs-agent, tool=plecs_model_status`）正常返回
PLECS 侧 10 个模型的真实状态——**这条链路是通的**。

实践含义：交互式 TUI 里从第二句起就能用；`codex exec` 是单轮，
若第一句就要用工具，先让它跑一条无害命令，或把任务拆成两句。
不建议为了抢这 0.3 s 去把 matplotlib / 历史波形恢复改成懒加载——窗口太窄，收益为零。

**验收**

```powershell
codex mcp list                        # 应出现 plecs-agent，Status=enabled
codex mcp get plecs-agent             # transport=stdio，核对 cwd 与两个超时
python test\v82_codex_mcp_test.py     # 16 项：两侧注册一致 + 真实握手 19 个工具
```

`codex exec` 里首个 step 的 `tool_search` 返回 0 条不算失败（见上节）；要看真章就跑两段式：

```powershell
codex exec --json --skip-git-repo-check -C D:\PLECS_AGENT --dangerously-bypass-approvals-and-sandbox "Step 1: run ping -n 3 127.0.0.1 with exec_command. Step 2: call the MCP tool plecs_model_status with {} and print its exact text output."
# 期望：出现 mcp_tool_call / server=plecs-agent / status=completed，且 result 里有 PLECS 模型清单
```

`v82_codex_mcp_test.py` 的 L3 是**按 Codex 配置本身**拉起进程做 `initialize` / `list_tools`，
所以它同时证明「配置文件写对了」和「这条命令在本机真能起来」；它不调用任何工具，
不连 PLECS、不写 `results\`。

> 同类服务 `easyeda-agent` 的移植方式完全相同，区别只是
> `command = 'C:\Program Files\nodejs\node.exe'`、
> `args = ['F:\soft\lceda-pro\easyeda-agent-main\mcp\src\server.mjs']`，
> 并把 `EASYEDA_BIN` 写进它自己的 `[...env]` 表。




`topology_builder` 算分支折点时用的是「从根元件出发的完整路径，再剥掉主干前缀」
（`routing.relative_points`），但它写出来的是**平铺**结构（`Branch` 从主干终点各自出发），
两者语义不匹配，于是 `BUCK_S1:2 → BUCK_D1:2` 拼成了 `(460,300) → (300,700)` 的斜线。
`routing.route_from` 的文档里记着同一类反例，`circuit_builder` 早改成了「从父点现算」，
`topology_builder` 漏改。现在分支统一用 `routing.route_from(主干终点, ...)`，并把
`chain` 显式置 `False`（链式要求折点是串联前缀，与 `route_from` 的语义冲突）。


---

## 1. 架构

```
┌──────────────┐   ① 自然语言任务
│   用户终端    │ ───────────────────────────┐
└──────────────┘                            │
                                            ▼
                             ┌────────────────────────────┐
                             │  agent/__main__.py  (CLI)   │
                             └────────────┬───────────────┘
                                          │
                    ┌─────────────────────┴─────────────────────┐
                    ▼                                           ▼
        ┌───────────────────────┐                   ┌────────────────────────┐
        │ agent/llm_client.py   │                   │ agent/mcp_client.py    │
        │ OpenAI 兼容 Chat API  │                   │ MCP stdio 客户端        │
        │ (httpx, DeepSeek)     │                   │ (官方 mcp SDK)          │
        └──────────┬────────────┘                   └───────────┬────────────┘
                   │ ② tools schema                             │ ③ 子进程
                   │ ④ tool_calls                               ▼
                   │ ⑥ tool 结果                      ┌──────────────────────────┐
                   ▼                                │ agent/mcp_launcher.py    │
        ┌───────────────────────┐                   │ stdout 净化 + 启动服务端   │
        │ agent/agent_loop.py   │                   └───────────┬──────────────┘
        │ 多轮工具循环 + 安全上限 │                               ▼
        └───────────────────────┘                   ┌──────────────────────────┐
                                                    │ server/mcp_server.py     │
                                                    │ FastMCP, 7 个工具         │
                                                    └───────────┬──────────────┘
                                                                │ XML-RPC
                                                                ▼
                                                    ┌──────────────────────────┐
                                                    │ PLECS (localhost:1080)   │
                                                    └──────────────────────────┘
```

一轮典型协作（**顺序由 LLM 决定，代码里没有硬编码**）：

1. `llm_client.chat(messages, tools=...)`：把 MCP 工具 schema 作为 function calling 传给模型。
2. 模型返回 `tool_calls` → `agent_loop` 逐个执行 → 结果作为 `role="tool"` 消息回填。
3. 重复 1–2，直到模型不再要求调用工具（`stop_reason="completed"`），
   或触发上限（`max_iterations` / `max_tool_calls` / `max_calls_per_tool`），
   此时追加一条"预算用尽"提示让模型只做总结。

## 2. 文件清单

| 文件 | 说明 |
|---|---|
| `agent/__init__.py` | 包导出 |
| `agent/config.py` | 环境变量配置解析、密钥脱敏、启动摘要 |
| `agent/llm_client.py` | OpenAI 兼容 `chat/completions` 客户端（重试/超时/错误分类） |
| `agent/mcp_client.py` | MCP stdio 会话、工具 schema → OpenAI tools、结果压平 |
| `agent/mcp_launcher.py` | 服务端启动器：把意外 `print` 导向 stderr，保持 stdout 纯净 |
| `agent/agent_loop.py` | Agent 主循环、三重上限、日志与运行记录 |
| `agent/__main__.py` | CLI：任务 / `--list-tools` / `--check-llm` |
| `agent/logs/` | 运行日志（UTF-8 `.log`）与运行记录（`.json`），自动创建 |

## 3. 依赖

全部复用已安装的包，**未新增任何依赖**：

| 包 | 已安装版本 | 用途 |
|---|---|---|
| `mcp` | 1.30.0 | 官方 MCP 客户端（stdio 传输） |
| `httpx` | 0.28.1 | 调用 OpenAI 兼容 API |
| `python-dotenv` | 1.2.4 | 可选加载项目根目录 `.env` |

> 为什么不用 `openai` 包：当前环境未安装，且只需一个 `chat/completions` 调用，用 `httpx` 更轻。

## 4. 配置

所有配置来自**环境变量**（也可写入项目根目录 `.env`），代码中不含任何密钥。

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `PLECS_AGENT_API_KEY` | – | 首选密钥名；未设置时依次回退 `DEEPSEEK_API_KEY`、`OPENAI_API_KEY` |
| `PLECS_AGENT_BASE_URL` | `https://api.deepseek.com` | OpenAI 兼容端点（可含 `/v1`） |
| `PLECS_AGENT_MODEL` | `deepseek-chat` | 模型名 |
| `PLECS_AGENT_TEMPERATURE` | `0.0` | 采样温度 |
| `PLECS_AGENT_LLM_TIMEOUT_S` | `180` | 单次 LLM 请求超时 |
| `PLECS_AGENT_SERVER_PATH` | `server/mcp_server.py` | 被拉起的 MCP Server |
| `PLECS_AGENT_MAX_ITERATIONS` | `8` | 最大 LLM 轮数 |
| `PLECS_AGENT_MAX_TOOL_CALLS` | `16` | 单次任务工具调用总数上限 |
| `PLECS_AGENT_MAX_CALLS_PER_TOOL` | `3` | 同一工具调用次数上限（防止反复仿真） |
| `PLECS_AGENT_TOOL_RESULT_MAX_CHARS` | `8000` | 回填给 LLM 的单条工具结果截断长度 |
| `PLECS_AGENT_LOG_DIR` | `agent/logs` | 日志目录 |
| `PLECS_AGENT_SAVE_TRANSCRIPT` | `1` | 是否写运行记录 JSON |

当前环境已存在 `DEEPSEEK_API_KEY`，因此无需额外配置即可运行。

## 5. 启动命令

在项目根目录 `D:\PLECS_AGENT` 执行：

```powershell
# 0) 无 LLM 的自检：能否连上 MCP Server、工具 schema 是否正确
python -m agent --list-tools

# 1) 只验证 LLM 配置与连通性
python -m agent --check-llm

# 2) 一条自然语言任务（V1 完成标准）
python -m agent "加载双向DCDC模型，运行一次仿真，分析输出波形，并告诉我输出电压、纹波及是否达到稳态。"

# 3) 不带参数时进入交互输入
python -m agent

# 4) 临时覆盖模型 / 轮数上限
python -m agent --model deepseek-chat --max-iterations 6 "..."
```

退出码：`0` 完成、`2` 配置问题、`3` MCP 连接失败、`4` LLM 失败、`5` 触发上限未完成。

前置条件：

- PLECS 已启动并开启 XML-RPC Server（默认 `http://localhost:1080`）。
- 目标模型名可被 `plecs.simulate()` 解析，例如 `双向DCDC`。

## 6. 安全边界（V1 强制）

| 约束 | 实现方式 |
|---|---|
| 只用现有 7 个工具 | 工具集在运行时从 MCP Server 动态获取，无硬编码；V2 仅追加 `set_component_parameters`，原有 6 个工具函数体未改动 |
| 不调用未授权/不存在的工具 | 本地白名单 `MCPToolClient.tool_names`，越权请求直接回绝给 LLM |
| 参数写入只改被点名的元件与参数 | 写入前先 `plecs.get` 校验参数存在性，任一不合法则整体不写入；`Name`/`Type` 身份字段只读 |
| 不保存/覆盖模型文件 | PLECS RPC 本身没有 save 方法；`set_component_parameters` 只调 `plecs.set` + `plecs.get` |
| 不自动调 PI | 系统提示禁止；写入值必须由用户显式给出 |
| 不无限次仿真 | `PLECS_AGENT_MAX_CALLS_PER_TOOL=3` + `MAX_TOOL_CALLS=16` + `MAX_ITERATIONS=8` |
| 不修改历史实验数据 | 只通过工具本身的行为新增 `results/runs/*.json`；不覆盖既有归档 |
| 不把 `detect_steady_state` 当已有工具 | 该工具不存在；系统提示要求明确标注"未验证" |

## 7. 日志与留痕

- 控制台日志同时写入 `agent/logs/agent_console_<时间戳>.log`（UTF-8）。
- 运行记录写入 `agent/logs/agent_run_<时间戳>.json`，包含：
  任务、停止原因、LLM 轮数、每次工具调用的参数/耗时/原文结果、
  完整 `messages` 对话、最终回答、上限配置、MCP 工具清单。
- 密钥只以 `****************65c9` 形式出现。

## 8. 已知限制

1. **没有"加载模型"工具**：7 个工具中没有 `load_model`。任务里的"加载模型"
   实际由 `simulate_model(model_name)` 触发（模型已由 PLECS 侧解析/打开）。
   若模型未在 PLECS 中打开且名字可解析，本版无法显式 open/save 模型。
2. **没有稳态判别工具**：`analyze_waveform` 只给窗口统计量，"是否达到稳态"
   只能靠近似判据推断，回答中必须标注"未验证"。
3. ~~**通道无语义**：MCP 只返回"通道 N"，没有信号名与单位~~ →
   **V7.3 已解决**（见 §14）：从 `.plecs` 的顶层 Output 端口往上游追一跳，
   给出「通道 1（电流, A；来源 Am1）」。但物理量只覆盖 Ammeter / Voltmeter /
   PowerMeter / Wattmeter 四类；上游是其他元件时明确写「未识别」，不猜单位。
4. **开关频率需人工/模型确认**：`switching_frequency_hz` 默认 20 kHz，
   若与模型实际频率不符，周期纹波统计会失真。
5. **`plot_waveform` 只返回图片路径**：LLM 无法读取 PNG 内容，无法做视觉核验。
6. **单进程内存**：Agent 每次运行拉起自己的 MCP Server 子进程，`latest_simulation`
   只在该子进程内有效；与 Cline 内已运行的 MCP Server（PID 常驻）互不干扰。
7. **网络抖动**：LLM 请求失败会重试 4 次并重建连接池；仍失败则本次任务以
   `stop_reason="llm_error"` 结束（实测遇到过一次 `WinError 10054`）。

## 9. 排障

| 现象 | 原因与处理 |
|---|---|
| `Failed to parse JSONRPC message from server` | 服务端 `print()` 写到了 stdout。本版通过 `mcp_launcher.py` 净化 stdout；若直接 `python server/mcp_server.py` 当 MCP 服务仍会复现 |
| `仿真失败：...Connection refused` | PLECS 未启动或 XML-RPC Server 未开（`localhost:1080`） |
| `[配置错误] 未找到 LLM API Key` | 未设置 `PLECS_AGENT_API_KEY` / `DEEPSEEK_API_KEY` |
| 中文乱码 | 用 `$env:PYTHONIOENCODING='utf-8'` 运行；日志文件本身是 UTF-8 |
| `stop_reason=max_iterations` | 调大 `--max-iterations` 或 `PLECS_AGENT_MAX_ITERATIONS` |


## 10. V2 增补：元件参数写入（`set_component_parameters`）

### 10.1 实测到的 PLECS RPC 能力（`localhost:1080`）

`system.listMethods()` 只返回 12 个方法：
`plecs.analyze / close / codegen / get / load / scope / set / simulate / statistics / webserver`
+ `system.listMethods / methodHelp`。**没有 `save`**，因此 RPC 侧不存在保存模型的路径。

| 方法 | methodHelp | 实测行为 |
|---|---|---|
| `plecs.get(path)` | "Get a parameter value." | 返回 `[[名称, 值], ...]`，元素均为字符串 |
| `plecs.set(path, name, value)` | "Sets a parameter to the given value." | 成功返回 `0`；参数名不存在 → `Fault -32500 "Unknown parameter"`；路径不存在 → `Fault -32500 "Invalid component path"` |
| `plecs.set(path/name, value)` | — | `Fault -32602 invalid method parameters`（签名必须是 3 个参数） |

关键坑：**`plecs.set` 不做值校验**。向 `双向DCDC/R1` 的 `R` 写入 `"not-a-number"` 同样返回 `0`，
因此"返回 0"不能作为成功判据，必须回读 `plecs.get` 比对。

### 10.2 工具 schema

```json
{
  "name": "set_component_parameters",
  "arguments": {
    "type": "object",
    "required": ["component_path", "parameters"],
    "properties": {
      "component_path": {"type": "string"},
      "parameters": {
        "type": "object",
        "additionalProperties": {"anyOf": [{"type": "string"}, {"type": "number"}, {"type": "integer"}, {"type": "boolean"}]}
      }
    }
  }
}
```

内部流程（全部校验通过才写入）：
入参校验 → `plecs.get` 读当前值并确认参数存在 → 逐项 `plecs.set` → 再 `plecs.get` 回读比对 → 输出前后对比。

### 10.3 实测记录（模型 `双向DCDC`，元件 `双向DCDC/Continuous PID\nController`）

| 阶段 | kp | 回读校验 |
|---|---|---|
| 修改前 | 0.046053 | — |
| `set_component_parameters({"kp": 0.06})` | 0.06 | 一致，已生效 |
| 恢复 `{"kp": 0.046053}` | 0.046053 | 一致，已生效 |

模型文件 `D:\PLECS4.7.5\projects\双向DCDC.plecs` 的 `LastWriteTime` 与 SHA256 在测试前后完全一致，
证明参数改动只存在于 PLECS 会话内存中。

---

## 11. V7.0：电路图观察工具（只读，MCP 新增 3 个）

### 11.1 为什么会有这一节

V4（PI 自主整定）、V5（元件放置 / 连线 / 拓扑生成）、V6（窗口识别与截图）
三套能力此前都只存在于 `agent/` 包的 CLI 与模块里，**MCP 层调不到**，
因此在对话里既看不见电路长什么样，也没法把整定引擎拉起来。

V7.0 先把其中**纯只读**的部分暴露成 MCP 工具，打通"看得见、看得懂"：

| 工具 | 作用 | 是否需要 PLECS 运行 | 是否改变状态 |
|---|---|---|---|
| `plecs_inspect_schematic` | 解析 `.plecs`，列出元件 / 参数 / 坐标 / 电气连接 | 否 | 否（只读文件） |
| `plecs_screenshot` | 截当前 PLECS 主窗口存 PNG，返回绝对路径 | 是（窗口须可见） | 否（不激活/不还原窗口） |
| `plecs_theory_pi` | 按小信号公式算两组 PI 初值 | 否 | 否（纯函数） |

原有的 7 个工具**函数体一行未改**，本节全部是追加。

### 11.2 三条硬约束（代码里已落实）

1. **不写模型、不动 PLECS 状态**：本节不调用 `plecs.set / save / simulate / close`，
   也不对窗口做任何激活、还原、移动、缩放。
2. **惰性导入 + stdout 重定向**：`agent/__init__.py` 会连带拉起
   `agent_loop` / `llm_client`，任何一次 `print` 到 stdout 都会破坏 MCP 的
   stdio 协议（客户端表现为 `Failed to parse JSONRPC message from server`）。
   因此 `_import_agent_module()` 用 `contextlib.redirect_stdout(sys.stderr)`
   包住整个导入过程，第一次调用工具时也不会污染协议通道。
3. **入参先校验、异常转中文**：所有异常都在工具内捕获并转成可读说明返回，
   绝不向上抛，避免把 MCP 调用变成崩溃。

### 11.3 `plecs_inspect_schematic` 输出示例

```
文件：D:\PLECS4.7.5\projects\BUCK.plecs
摘要：BUCK.plecs：35 个元件、20 条连线、17 种类型（Ammeter, Capacitor, ...）

元件（共 35 个，显示 35 个）
    1. Goto  <Goto>  @(710,65)  rotation=0
       Tag=pwm，Visibility=1
    4. Discrete PID\nController  <Reference>  @(200,85)  rotation=270
       cont_type=5，par_source=1，kp=0.01，ki=2，kd=0，...，up_limit=10，low_limit=0
    5. FETD2  <MosfetWithDiode>  @(865,340)  rotation=270
       Ron=0，s_init=0，thermal=，Rth=0，T_init=

电气连接（端子 → 对端端子）
  FETD2.1 → L2.1
  ...
```

设计要点：
- 单次最多列 300 个元件（`MAX_INSPECT_COMPONENTS`），超出部分明确标注省略；
- 单个参数值截断到 48 字符（`MAX_PARAMETER_TEXT`），因为 Scope 类元件带长 base64 子块；
- 参数值里的换行替换为空格，避免破坏行结构。

### 11.4 `plecs_screenshot` 的只读语义

窗口最小化时**如实报错，不替你还原窗口**：

```
没有可截图的 PLECS 窗口：WindowNotFoundError: 没有找到「可见且非最小化」的 PLECS 主窗口。
  - hwnd=1119672 标题='BUCK *' PID=25196 尺寸=160x28 位置=(-32000,-32000) 可见=是 最小化=是
处理方式：把 PLECS 主窗口从最小化恢复后重试。
（本工具只读观察，不会替你激活或还原窗口。）
```

`file_name` 只保留 `[A-Za-z0-9_-汉字]`，其余字符替换为 `_`，防止路径穿越；
同名文件自动加 `_2`、`_3` 后缀，**不覆盖**已有截图。

### 11.5 `plecs_theory_pi` 的公式与边界

```
电流内环：kp_i = 2π·fc_i·L / V_drive    ki_i = kp_i·r / L
电压外环：kp_v = 2π·fc_v·C              ki_v = kp_v / (R·C)
```

- 全部输入必须是 SI 单位（H / F / Ω / V / Hz），不接受 `220µH` 这类带词头写法；
- `plant="vin"`（buck / 降压侧）或 `"vout"`（boost / 升压侧，需同时给 `v_out_v`）；
- `r` 必须 > 0，否则 `Ki = Kp·r/L` 退化为 0（PI 变纯 P），模块直接拒绝；
- 饱和约束、带宽分离约束、RHP 零点约束由 `pi_calculator` 逐条检查并在结果里列出；
- 输出结论在前、完整推导在后，并附"结果只是迭代起点，最终由真实仿真决定"的提示。

### 11.6 验证记录（`test/v70_readonly_tools_test.py`）

用 MCP 实际使用的解释器 `D:\Python\python.exe`（3.14.10）运行：

```
通过 29 项，失败 0 项
全部通过。   EXITCODE=0
```

覆盖项：
- 3 个新工具可从 `mcp_server` 取到且 `callable`；
- 既有 7 个工具**未被破坏**（逐个 `callable` 检查）；
- `MCP.list_tools()` 实际注册 **10 个**工具（7 旧 + 3 新）；
- `plecs_inspect_schematic` 解析 BUCK.plecs：含文件名 / 元件清单 / 电气连接段 / FETD2，长度 < 200KB；
- 输入校验：空路径、非 `.plecs` 后缀、文件不存在 → 均返回中文"参数无效"；
- `plecs_screenshot`：窗口最小化时返回含"最小化"的操作提示而非抛异常；
- `plecs_theory_pi`：`kp_i=0.0230383`、`ki_i=5.23599`、`kp_v=0.29531`、`ki_v=20.944`
  与手算**逐位一致**；NaN 电感、`r=0`、非法 `plant`、`plant="vout"` 缺 `v_out_v`
  → 均被拒绝。

### 11.7 让新工具生效

MCP 配置：`C:\Users\21567\.cline\data\settings\cline_mcp_settings.json`

```json
{
  "mcpServers": {
    "plecs-agent": {
      "command": "D:\\Python\\python.exe",
      "args": [
        "D:\\PLECS_AGENT\\agent\\mcp_launcher.py",
        "D:\\PLECS_AGENT\\server\\mcp_server.py"
      ],
      "disabled": false,
      "autoApprove": []
    }
  }
}
```

改完代码后需要**重启 MCP Server**（Cline 的 MCP Servers 面板 → Restart，
或重载窗口）才会出现新的 3 个工具。

### 11.8 已知限制

1. 本节**只能看、不能画**。`component_placer` / `topology_builder` 具备写新文件的能力，
   但尚未暴露成 MCP 工具（V7.1 计划）。
2. `plecs_screenshot` 要求窗口可见且非最小化；仓库里的 `gui_session` 明确拒绝
   为截图去激活窗口，这是刻意设计，不是缺陷。
3. `plecs_inspect_schematic` 读的是**磁盘文件**，与 PLECS 内存里当前被修改过的
   状态可能不一致（例如 PLECS 里改了 `kp` 但没保存，文件里还是旧值）。

---

## 12. V7.1：图生工具与端到端实测（含一个必须正视的缺陷）

### 12.1 新增的两个工具

| 工具 | 作用 | 是否改变状态 |
|---|---|---|
| `plecs_build_topology` | 生成开环 BUCK 到**新文件**（复用 V5.2 `build_buck`） | 只写新文件 |
| `plecs_open_model` | RPC `plecs.load` 载入 `.plecs` 并回读校验 | 会在 PLECS 新开模型窗口 |

`plecs_screenshot` 同时增强了 `title_contains` 参数：可按标题关键字选择窗口
（多模型同开时必需，见 12.4）。

### 12.2 `plecs_open_model` 的护栏与「同路径 close→load」

`plecs.load` 可能替换当前模型，同时它有一个更容易踩的坑：
**对已经打开的同一路径，`plecs.load` 只把窗口提到前面、不会重读磁盘。**
V7.5 实测：改完 `.plecs` 再 `plecs_open_model` 同一路径，截图里仍是旧电路，
一度被误判成"生成器没写对"。因此本工具现在会在 load 前先 `plecs.close`
同路径模型（用 `plecs.statistics()` 按 filename 比对），让磁盘成为唯一来源。

护栏（`close` 会丢弃未保存修改，所以这几条仍然保留）：

1. **读不到窗口标题 → 拒绝**。窗口最小化时无法证明"当前模型已保存"，
   默认不执行，提示恢复窗口或显式确认。这一条是实测补上的：
   初版把"读不到标题"当成"没有未保存修改"，等于护栏形同虚设。
2. **标题含 `*` → 拒绝**（`*` 是 PLECS 的未保存标记），提示先 Ctrl+S。
3. **必须 `confirm_open=True`** 才能越过上述两条。

### 12.3 端到端实测记录（真实执行，非模拟）

```
1. plecs_build_topology(template=BUCK.plecs, 50V/300µH/1000µF/30Ω/20kHz/D=0.5)
   → 自证 11 项全 [OK]，输出 results\TEST\v71_demo_buck.plecs
2. plecs_open_model(v71_demo_buck.plecs)
   → plecs.load 返回 0，模型名 v71_demo_buck，TimeSpan=20 MaxStep=1e-3
3. plecs_screenshot(title_contains="v71_demo_buck")
   → 抓到 1936x1053 画面；元件树出现全部 10 个新元件
4. RPC plecs.get 逐个读新元件
   → 10/10 存在，参数逐项正确（见 12.5）
```

### 12.4 实测发现：`plecs.load` 是**在独立窗口**打开的

`load` 之后主窗口仍是原来的模型，新模型在另一个顶层窗口里。
首次截图抓错了窗口（抓到旧的 `BUCK副本`），因此给 `plecs_screenshot`
补了 `title_contains`。实测窗口清单：

```
1119672 | 'BUCK副本'                     | 1936x1056
1183612 | 'v71_demo_buck'                | 1936x1053   ← load 的结果
1378800 | 'Diagnostics: v71_demo_buck'   |  518x486    ← 诊断窗口
2100416 | 'Library Browser'              |  160x28
```

**教训：只要模型有诊断信息，PLECS 会额外弹一个 `Diagnostics: <模型名>` 窗口。
抓它就能直接读出错误信息**，这是比肉眼检查更可靠的验收手段。

### 12.5 实测结论：元件层成功，连线层失败

**成功的部分**（RPC 逐个回读，逐项核对）：

| 元件 | 类型 | 参数 |
|---|---|---|
| BUCK_S1 | Mosfet | Ron=0.01 |
| BUCK_L1 | Inductor | L=0.0003 |
| BUCK_D1 | Diode | Vf=0, Ron=0.01 |
| BUCK_C1 | Capacitor | C=0.001 |
| BUCK_R1 | Resistor | R=30 |
| BUCK_V_dc | DCVoltageSource | V=50 |
| BUCK_PWM | PulseGenerator | f=20000, DutyCycle=0.5 |
| BUCK_Vm1 | Voltmeter | — |
| BUCK_GND | Ground | — |
| BUCK_OUT | Output | Width=auto（PLECS 把写入的 -1 规范化了） |

**失败的部分**：`Diagnostics: v71_demo_buck` 报了 **7 个红色错误**，全部形如

```
Cannot create connection to terminal 2 of v71_demo_buck/BUCK_S1
Cannot create connection to terminal 1 of v71_demo_buck/...
```

即：**元件放对了，连线 PLECS 不认。**

### 12.6 为什么 `_verify_build` 的自证没能发现

`topology_builder._verify_build()` 做的是**文件层**比对：重新解析生成的
`.plecs`，核对 `Connection` 块数量、`SrcComponent/DstComponent` 端子号、
以及重算的电气网络是否与设计一致。这些**全部通过**。

但它验不了一件事：**PLECS 渲染时认不认这条连接**。
自证通过 ≠ PLECS 可用，这是本次实测最大的收获。

### 12.7 根因分析（对比原模型 vs 生成文件）

原模型里能正常工作的连接，折点构成**正交路径**：

```
Connection {
  SrcComponent "R3"   SrcTerminal 2
  Points [635, 560]
  Branch { Points [570, 560]
    Branch { Points [540, 560]
      Branch { Points [515, 560]
        Branch { Points [450, 560]
          DstComponent "FETD3"  DstTerminal 2 }}}}
```

注意所有 `Points` 的 y 都是 **560** —— 一条水平线上逐级折行。

而生成的新连接只有一个**孤立折点**，且位于两端元件之间的空白处：

```
Connection {
  SrcComponent "BUCK_V_dc"  SrcTerminal 1
  Points [330, 1260]            ← 只有一个点，且不在端子轴线上
  DstComponent "BUCK_S1"    DstTerminal 1
}
```

`topology_builder` 顶部注释里的假设是：

> 每条连接都在元件外的空白处给一个折点 …… 由 PLECS 把线接到两端端子中

实测证明**该假设在 PLECS 4.7 上不成立**：孤立的空白折点无法让 PLECS
建立到端子的连接。端子本体坐标必须参与折点布局（至少要让折点落在
端子所在的正交轴线上），否则 PLECS 报 `Cannot create connection`。

### 12.8 修复方向（尚未实施）

1. **算出真实端子坐标**：从同类型元件的既有连线反推「元件 Position/Direction
   → 端子偏移」映射，据此生成落在端子轴线上的折点。这是最正统的做法。
2. **或改用两段折点**：`Points` 给两个点，先沿 Src 端子轴向、再沿 Dst 端子
   轴向，强制构成正交路径。
3. **验收必须加一步**：生成后 `load` → 抓 `Diagnostics: <模型名>` → 有错误即判定失败。
   也就是把 12.5 的实测流程固化进 `_verify_build` 之后的校验环节。

在上述任一项落地前，**`plecs_build_topology` 的连线层应视为不可用**：
元件可用、拓扑可用、连线需人工补。工具返回值里的"自证全部通过"
只代表文件层一致，不代表 PLECS 可用 —— 这一点已在 docstring 中如实标注。

### 12.9 V7.1 验证记录

```
test/v70_readonly_tools_test.py  → 通过 31 项，失败 0 项  EXITCODE=0
test/v71_build_open_test.py      → 通过 50 项，失败 0 项  EXITCODE=0
MCP.list_tools()                 → 12 个工具（7 旧 + 3 只读 + 2 图生）
```

`v71_build_open_test.py` 的安全设计：测试 `plecs_open_model` 前把
`mcp_server.proxy` 换成假对象，并伪造 `gui_session.get_window_info` 的返回，
因此**绝不会真的向 PLECS 发起 `plecs.load`**，同时能确定性覆盖
「未保存 / 读不到标题 / 已保存 / 显式确认」四种场景。



## 13. V7.2：闭环 PI 整定工具（`plecs_tune_pi`，第 13 个 MCP 工具）

### 13.1 为什么加这个工具

V4.0 起 `agent/tuning/engine.py`（约 1500 行）就具备完整的闭环整定能力：
安全门、参数边界、最佳记录追踪、一致性校验、实验记忆、多轮决策链留痕。
但它此前只通过 `agent/auto_tuner.py` 的 30 个 CLI 参数暴露 —— LLM 完全用不到。

结果就是：**「帮我调一下这个 PID」这种最自然的任务做不了**。Agent 只能给
`plecs_theory_pi` 的公式初值，不能闭环迭代；而闭环能力其实早就写在仓库里了。

V7.2 把 `AutoTuner` 包成一个 MCP 工具，一步把「已有的能力」变成
「LLM 可调用的能力」。

### 13.2 能力分层

| 层次 | 工具 | 依据 | 可信度 |
|---|---|---|---|
| 公式初值 | `plecs_theory_pi` | 小信号模型 | 迭代起点，不保证达标 |
| 真实闭环整定 | `plecs_tune_pi` | 真实 PLECS 仿真 + LLM 决策 | 带检查项的结论 |

两者不可互相冒充：前者没有仿真，后者才有「超调 / 调节时间 / 稳态误差」
这类实测指标。

### 13.3 内部流程

```
reload_model（close→load，可关闭）
  → 读电路参数算理论初值（use_theory）
  → 静态安全检查（PI 值是否在物理可接受范围）
  → 分阶段短时试运行（0.05s → 0.2s → …，任一阶段异常即停）
  → 多轮：写 PI → 回读校验 → 仿真 → 算指标（超调/调节时间/稳态误差/|iL|峰值）
          → LLM 决定下一组 Kp/Ki → 参数守卫裁剪
  → 取历史最优做完整复现（full_stop_s）
  → summary.json / summary.md / ledger.json / experiment_memory.jsonl
```

任一环节抛异常都不会「悄悄继续」：安全检查不通过就中止，参数回读不一致
就报错，工具最终返回「整定未完成 + 异常类型 + 日志路径 + 可执行提示」。

### 13.4 关键实现：进程内通道注入

`PlecsBridge` 原本在 `connect()` 里用 `MCPToolClient` 另起一个 MCP Server
子进程。整定由 MCP Server 自己发起时，再起子进程既慢、又会在 stdio 上叠一层。
V7.2 做了两处最小改动：

| 文件 | 改动 | 兼容性 |
|---|---|---|
| `agent/tuning/bridge.py` | `PlecsBridge(..., client=None)`：注入时复用，且 `close()` 不关外部通道 | CLI 不传 client，行为不变 |
| `agent/tuning/engine.py` | `AutoTuner(..., bridge=None)`：显式 bridge 优先 | 同上 |

`server/mcp_server.py` 新增 `_LocalMCPToolClient`：把 `get_component` /
`set_component_parameters` / `simulate_model` / `analyze_waveform` 四个本进程
函数包装成 `MCPToolClient` 的接口。**只放行这四个**，不扩大成任意调用口；
错误文本同样带 `[工具返回错误]` 前缀，`PlecsBridge` 的失败判定不受影响。

顺带的好处：整定结束后 `latest_simulation` 就在本进程内存里，可以直接
`analyze_waveform` / `plot_waveform` 复核最后一轮波形。


### 13.5 安全边界

- **不保存、不覆盖任何 `.plecs` 文件**：整定只写 PLECS 内存；
- 但 `reload_model=True` 会 **close → load**，未保存的修改会丢 —— docstring 已标注；
- 全部入参在触碰 PLECS 之前校验完毕，任一不合法即整体不执行；
- `max_rounds` 硬顶 30，防止一次调用跑到几十分钟；
- 没有 LLM 配置时停在配置这一步，并提示改用 `safety_only=True`；
- 失败时返回「整定未完成 + 类型 + 日志路径 + 提示」，不向上抛栈。

### 13.6 两种用法

```python
# (1) 只确认链路通：不需要 LLM，不搜索参数，不评价控制好坏
plecs_tune_pi(
    model_name="双向DCDC",
    model_file=r"D:\PLECS4.7.5\projects\双向DCDC.plecs",
    ctrl_voltage="双向DCDC/Continuous PID\nController1",
    ctrl_current="双向DCDC/Continuous PID\nController",
    safety_only=True,
)

# (2) 完整整定：需要项目根 .env 里的 API key
plecs_tune_pi(
    model_name="双向DCDC",
    model_file=r"D:\PLECS4.7.5\projects\双向DCDC.plecs",
    ctrl_voltage="双向DCDC/Continuous PID\nController1",
    ctrl_current="双向DCDC/Continuous PID\nController",
    goal="把高压母线稳定在 60V，超调不超过 2%",
    max_rounds=6,
)
```

> 路径里的 `\n` 是**真实换行符**（PLECS 用它分隔子元件名），不是两个字符。
> 不确定时先用 `plecs_inspect_schematic` 打印元件清单照抄。

### 13.7 已知限制

1. **只支持双闭环**：一个电压外环 PID + 一个电流内环 PID，且只调 kp/ki。
   单环 / 三环 / 需要 kd 的结构用不了。
2. **通道映射沿用 V4.x 的模型假设**：`engine.py` 的 `_conclusions()` 里写死了
   「ch1 = VHV」这类含义，换模型要先改代码，不是通用的。
3. **同步阻塞**：一次整定期间 MCP Server 不响应其他请求。
4. **`safety_only` 只验链路**：它不评价控制好坏；若模型本身的 PI 很离谱，
   它会如实报「异常」，那不代表工具坏了。
5. **理论初值依赖元件识别**：`agent/optimizer` 认不出 R/L/C 时会退回
   `1/1/1/1` 起点，整定仍能跑但更费轮次。

### 13.8 V7.2 验证记录

```
test/v72_tune_pi_test.py     → 通过 60 项，失败 0 项  EXITCODE=0
test/v71_build_open_test.py  → 通过 51 项，失败 0 项  EXITCODE=0（注册数断言已更新为 13）
MCP.list_tools()             → 13 个工具（7 旧 + 3 只读 + 2 图生 + 1 整定）
plecs_tune_pi.inputSchema    → required 只有 model_name / model_file / ctrl_voltage / ctrl_current
```

`v72_tune_pi_test.py` 的安全设计：全程假 proxy + 打桩的
`PlecsBridge.reload_model`，**绝不会**向 PLECS 发起 get/set/close/load/simulate，
也不启动 LLM；整定产物写入临时目录，不污染 `results/` 与 `agent/logs/`。
它覆盖的 8 组：

| 组 | 覆盖内容 |
|---|---|
| 0 | 13 个工具注册、必填参数只有 4 个 |
| 1 | 假 proxy 安装、整定产物改道临时目录 |
| 2 | 15 种非法入参全部在触碰 PLECS 之前被拒 |
| 3 | `_LocalMCPToolClient` 白名单、错误前缀、关闭后拒绝 |
| 4 | 注入通道不建子进程；不注入时仍按原行为自建并自关 |
| 5 | `AutoTuner` 采用显式 bridge；默认路径仍是 `PlecsBridge` |
| 6 | 无 LLM 配置时停在配置这一步并给出替代方案 |
| 7 | PLECS 侧重载失败 → 返回可读报告，且真的没有 close/load |
| 8 | `_run_coroutine_blocking` 在活动事件循环里也不崩 |

### 13.9 下一步（尚未实施）

1. **把 API key 检查提前到每次调用入口**：目前 `safety_only=False` 才检查，
   完整整定若配置有误会在引擎启动后才暴露，浪费一次模型重载。
2. **`analyze_waveform` 内置稳态判别**：整定侧已有判据（见 `metrics.py`），
   分析工具侧还是「只给窗口统计」，README §8.2 的缺口依然成立。
3. ~~**通道命名与单位**：`_declare_output_terminals` 已经知道 Output 元件的名字，
   但工具仍只返回「通道 N」~~ → **V7.3 已实施**，见 §14。
4. **生成后 PLECS 侧验收**：`plecs_build_topology` 需要 `load` → 抓
   `Diagnostics` → 有错即判失败（README §12.8 第 3 条）。
5. **多跳信号追踪**：通道语义（§14）目前只追一跳，中间隔了 `Goto/From` 或
   `Sum` 就断链、只能标「未识别」（§14.8 第 2 条）。补上跨跳转追踪后，
   「未识别」的比例会明显下降。

## 14. V7.3：通道语义（`analyze_waveform` / `plot_waveform` 带上名称与单位）

### 14.1 为什么会有这一节

V7.2 之前，所有工具都只输出「通道 1」「通道 2」。于是同一个问题反复出现：

- `analyze_waveform(0)` 得到 `平均值：12.0003`——这是母线电压 12 V，还是电感电流 12 A？
- `plot_waveform(0)` 画出来的图纵轴写着「幅值」，无法判断量纲；
- 整定引擎按通道号取指标（`channel_index=0` 是电压、`1` 是电流），
  这个约定只存在于调用方的记忆里，工具本身不知道。

§8 的第 3 条把这件事记为「通道无语义」。本版把它解决掉。

### 14.2 语义从哪来：一条可在文件里逐跳复核的证据链

关键发现：`.plecs` 文件本身就完整记录了「通道 → 信号源」的关系，
不需要向 PLECS 提问，也不需要靠元件名去猜。

以 `D:\PLECS4.7.5\projects\双向DCDC.plecs` 为例（行号为真实文件行号）：

```
  59:   Terminal {
  60:     Type          Output        ← ① 根级声明：这个模型有 1 个输出端口
  61:     Index         "1"
  62:   }

1575:       Type          Output        ← ② 哪个元件承载端口 1
1576:       Name          "Out1"
1583:         Variable      "Index"     ←    由元件的 Index 参数决定：1
1584:         Value         "1"

  Connection {                     ← ③ Out1 的输入端接在谁身上
    SrcComponent  "Am1"  SrcTerminal 3
    DstComponent  "Out1" DstTerminal 1

  Component { Type Ammeter; Name "Am1" }   ← ④ 上游类型决定物理量：电流 → A
```

四跳连起来就是完整的判定：

| 跳 | 事实 | 由谁提供 |
|---|---|---|
| ① | 通道数 = 根级 `Terminal{Type Output}` 个数 | `_count_root_output_terminals` |
| ② | `Values[k]` 对应端口 `k+1` 上的 Output 元件 | Output 元件的 `Index` 参数 |
| ③ | 该端口的信号来自 `Am1` 端子 3 | `Connection` / `connection_map()` |
| ④ | `Am1` 是 `Ammeter` → 电流 / A | `_OUTPUT_SOURCE_QUANTITY` |

任何一跳取不到，就降级（见 §14.4），**绝不**用「名字里带 V 所以是电压」这种猜测。

上面 ①②③ 都用 `agent/plecs/component_placer.PlecsDocument` 的只读视图完成，
不新增解析器，也不依赖 PLECS 是否在运行。

### 14.3 数据结构

`describe_output_channels(model_name, model_file=None)` 返回：

```python
{
  "ok": True,
  "model_file": r"D:\PLECS4.7.5\projects\双向DCDC.plecs",
  "channels": [
    {"index": 0, "port": 1, "component": "Out1",
     "source": "Am1", "source_terminal": 3, "source_type": "Ammeter",
     "quantity": "电流", "unit": "A", "label": "电流（Am1）"}
  ],
  "notes": []
}
```

- `index` 是 **0 基**，与 `latest_simulation["values"]` 直接对齐；
- `port` 是文件里的 1 基端口号，出问题时可回到 `.plecs` 对照；
- 整份结构随仿真数据一起走：`latest_simulation["channels"]`(内存) →
  `latest_simulation.json` / `runs\<run_id>.json`(磁盘) → `load_simulation_run`。

模型名的解析顺序（`_resolve_model_file`，只认这三个根，不全盘递归）：
`D:\PLECS4.7.5\projects` → `results\schematics` → `results\TEST`，
先找 `<模型名>.plecs`，再找一层子目录。模型名里带路径分隔符直接拒绝。

### 14.4 三档降级：不猜，但要说清楚

| 情况 | 输出 | 说明落点 |
|---|---|---|
| 拿到物理量 | `通道 1（电流, A；来源 Am1）` | — |
| 找到 Output 元件，但上游不是已知类型 | `通道 1（未识别；Output 元件 Out1，上游 Sum9）` | `notes` 写明是哪个类型不认识 |
| 找不到文件 / 模型没有 Output 元件 / 语义与通道数不符 | `通道 1（未命名）` | `notes` 写原因，落到 `channel_meta_note` |

已知物理量映射只有四条，且每条都由「元件类型」决定而非名字：

```python
_OUTPUT_SOURCE_QUANTITY = {
    "Ammeter": ("电流", "A"),
    "Voltmeter": ("电压", "V"),
    "PowerMeter": ("功率", "W"),
    "Wattmeter": ("功率", "W"),
}
```

不在表里的类型（`Sum`、`Function`、`RelationalOperator`…）一律「未识别」——
宁可少给信息，也不给错单位。

### 14.5 向后兼容：旧记录照常加载

`simulate_model` / `_build_payload` / `_validate_run_payload` /
`load_latest_simulation` / `load_simulation_run` 五处都按同一原则处理：

- **写**：语义项数与 `values` 通道数不等时**不写入**（`channels: null`），
  避免把错位的说明带给下一份记录；
- **读**：结构不合法（不是数组、长度不符）时**丢弃而不是报错**——
  它是附加说明，不是波形数据，不能让一份完好的波形加载失败；
- 旧 JSON 没有这两个字段时行为与 V7.2 完全一致（`channels=None`，不产生告警）。

### 14.6 显示层的改动（以及为什么数值行一个都没动）

| 位置 | 之前 | 现在 |
|---|---|---|
| `simulate_model` 通道行 | `通道 1：最小值=…` | `通道 1（电流, A；来源 Am1）：最小值=…` |
| `simulate_model` 末尾 | — | 有降级时追加 `通道语义说明：…` |
| `analyze_waveform` 头部 | `分析通道：1` | `分析通道：1（电流, A；来源 Am1）` + `单位：A（下列数值均为此单位）` |
| `plot_waveform` 标题 | `模型 \| 通道 1 \| …` | `模型 \| 通道 1：电流, A；来源 Am1 \| …` |
| `plot_waveform` 纵轴 | `幅值` | `幅值 (A)` / `幅值（单位未知）` |
| `load_simulation_run` | 只有通道数 | 追加 `通道语义：` 列表 |
| `list_simulation_runs` | 只有通道数 | 新记录多一行 `通道语义：…`；旧记录照旧 |

**`analyze_waveform` 的数值行格式一个字都没改**，这是刻意的：
`agent/tuning/engine.py` 依赖 `平均值（采样点算术平均）：` 这类前缀解析浮点数，
往数值后面加单位后缀会把整定引擎一起弄坏。单位只在头部单独声明一次。

`describe_channel_text` / `format_channel_heading` 这两个渲染函数被
四个消费点（simulate / analyze / plot / load）共用，保证写法统一。

### 14.7 验证记录（`test/v73_channel_semantics_test.py`）

全程只读：`.plecs` 只解析、假 proxy 拦掉所有 XML-RPC、
`persist_simulation` 打桩、绘图目录改到临时目录。**75 项断言全部通过。**

| 组 | 覆盖内容 |
|---|---|
| 0 | 15 个工具注册没被破坏（V7.4 后），analyze / plot 仍在 |
| 1 | 双向DCDC 的完整证据链（Out1 ← Am1.3 ← Ammeter → 电流/A），并与根级端子数交叉验证 |
| 2 | 三条降级路径：无 Output（BUCK）、文件缺失、模型名带路径分隔符 |
| 3 | 渲染三档：有单位 / 未识别 / 未命名（含越界、非字典项） |
| 4 | payload 往返：写盘带语义、读回还原、长度不符丢弃、旧字段缺失照常加载 |
| 5 | `attach_channel_semantics` 只算一次、通道数不符时不写入 |
| 6 | `analyze_waveform` 头部带语义且数值行格式不变 |
| 7 | `plot_waveform` 标题/返回文本带语义，PNG 落到临时目录 |
| 8 | `simulate_model` 仿真结束即有语义；无 Output 的模型仍能回报结果 |
| 9 | `list_simulation_runs` 展示语义、旧记录不出该行、元数据仍丢弃 time/values |

真实模型端到端只读核对（不触达 PLECS）：

```
describe_output_channels("buck_20261106_180938")
→ ok=True
  file = D:\PLECS_AGENT\results\TEST\buck_20261106_180938.plecs
  channels = [{component: "BUCK_OUT", source: "BUCK_Vm1",
               source_type: "Voltmeter", quantity: "电压", unit: "V"}]
  notes = []
```

即 `plecs_build_topology` 生成的模型也能被正确认成「电压 / V」，
说明这条链对「手写模型」和「工具生成的模型」都成立。

回归：`v70` 31 项、`v71` 51 项、`v72` 60 项全通过，
`python -m compileall server/mcp_server.py` 无告警。

### 14.8 已知限制

1. **只认四类物理量**：Ammeter / Voltmeter / PowerMeter / Wattmeter。
   上游是 `Sum`、`Function` 这类信号处理元件时只能标「未识别」——
   要支持就得继续往上游追（多跳），本版没做。
2. **只追一跳**：`Out1 ← Am1.3` 是直接连线。中间隔了 `Goto/From` 或
   `Sum` 会追不到真实信号源（`connection_map` 不跨 Goto/From 跳转）。
3. **依赖模型名能定位到文件**：只在三个已知根目录里找。模型若放在别处，
   通道语义会降级成「未命名」。目前没有暴露「手动指定模型文件」的 MCP 工具；
   只能在 Python 里调 `describe_output_channels(model_name, model_file=...)`
   显式给路径（V7.4 起可用 `plecs_model_status(model_name=...)` 直接查语义，见 §15.2）。
4. ~~**语义不参与计算**：`analyze_waveform` 仍按调用方给的 `channel_index` 取通道，
   不会自动判断「哪个通道是电压」~~ → **V7.4 已实施**：
   `analyze_waveform(channel="Am1")` 可按名选通道（§15.4），
   整定引擎也用 `resolve_channels` 按语义取数（§15.5）。
5. **历史记录里的语义是「当时算的」**：`runs\*.json` 中的 `channels` 在仿真当时写入，
   之后若改了电路（把 Ammeter 换掉），旧记录里的说明不会跟着变。
   V7.3 之前的历史记录（如本机 `results\runs` 下的 101 条）没有该字段，
   列表与 `load_simulation_run` 都如实说明「未记录」，不会现场补算。

## 15. V7.4：模型状态、参数落盘、按名选通道（MCP 共 15 个工具）

### 15.1 这一版要补的三个缺口

| 缺口 | 之前的后果 | 本版做法 |
|---|---|---|
| 不知道 PLECS 里到底开着哪些模型 | `simulate_model(model_name=...)` 只能靠猜；模型名错就报「找不到模型」，得让用户回窗口里看 | `plecs_model_status`：RPC `plecs.statistics()` 只读列清单（§15.2） |
| 参数改完落不到文件 | `set_component_parameters` 只改内存（§10.3 实测过：文件 SHA256 不变）；关掉 PLECS 就丢 | `plecs_patch_model`：把改动写进**新** `.plecs` 并逐项自证（§15.3） |
| 通道只能按编号取 | 换模型 / 换接线，`channel_index=0` 就可能悄悄变成另一个物理量 | `analyze_waveform(channel="Am1")` 按名选通道（§15.4）；整定引擎按语义取数（§15.5） |

后两条正是 §14.8 第 3、4 条记下的「未做」，这一版补上了；
第一条（不知道该往哪个模型名上调）是使用过程中暴露的新缺口。

### 15.2 `plecs_model_status`：先看清楚有什么，再动手

数据只来自 RPC `plecs.statistics()`——不载入、不仿真、不改参数。
本机实测输出（PLECS 4.7，14 个打开项）：

```
PLECS 侧共 14 个模型（其中库模型 10 个）

  ✓ Components  [库]  state=idle  D:\PLECS4.7.5\Components.plecs
  ✓ plecspil  [库]  state=idle  D:\PLECS4.7.5\plecspil.mdl
  ...
  ✓ buck_20261106_180938  [模型]  state=idle  D:\PLECS_AGENT\results\TEST\buck_20261106_180938.plecs
  ✓ 双向DCDC  [模型]  state=idle  D:\PLECS4.7.5\projects\双向DCDC.plecs

文件存在性：14/14 个路径可读
```

- 每行第一个字段就是 `simulate_model(model_name=...)` 要传的名字（实测可直接用）；
- `[库]` 来自 `statistics` 的 `library` 字段——库模型进不了仿真清单，
  显式标出来省得调用方拿库名去试；
- `state=idle` / `running` 等原样转述，不做二次解释；
- 末尾额外做一次**文件存在性**核对：路径不可读时标出，而不是假装没问题。

**降级**：PLECS 没启动、或该版本没有 `statistics` 时，退回扫描
`projects` / `results\schematics` / `results\TEST` 三个根目录，
并**明确写出**「以下只是磁盘上的文件，不代表已载入 PLECS」——
这两件事必须区分，否则调用方会误以为可以直接 `simulate_model`。

传 `model_name` 可只查一个模型，并顺带解析它的顶层输出通道语义（§14.2 那条证据链）：

```text
模型：双向DCDC
状态：state=idle，库模型：否
文件：D:/PLECS4.7.5/projects/双向DCDC.plecs

顶层输出通道：1 个
  通道 1（电流, A；来源 Am1）← Output 元件 Out1（Index=1）

下一步：simulate_model(model_name="双向DCDC")；要核对电路用 plecs_screenshot 或 plecs_inspect_schematic。
```

（这是本机真实捕获的输出，不是示意图。）

### 15.3 `plecs_patch_model`：把参数真正写进 `.plecs`

`set_component_parameters`（§10）走的是 RPC `plecs.set`，**只改 PLECS 内存**；
`.plecs` 文件的 SHA256 在测试前后完全一致（§10.3 实测）。想让改动持久化，
以前只能让用户回窗口按 Ctrl+S。本工具直接把「参数 → 值」写进文件里的
`Value` 行，不经过 PLECS。

**五条安全约定**（写盘是不可逆动作，宁可拒绝也不误改）：

| 约定 | 行为 |
|---|---|
| 只写新文件 | 参数就叫 `source_file` / `output_file`；输出缺省为 `results/TEST/<stem>_patched_<时间戳>.plecs`，**永远不覆盖源文件** |
| 拒绝原地改 | `output_file` 与 `source_file` 归一化（绝对路径 + 大小写）后相同 → 直接拒绝 |
| 先校验后写 | 元件名、参数名、值合法性、`overwrite` 授权全部校验通过才动笔；任一项不合法则**一个字节都不写** |
| 只动目标行 | 只替换命中元件的目标 `Value` 行，其余行原样保留（不做「整段重排」） |
| 写完自证 | 重新解析输出文件逐项对账，把证据打印出来（见下） |

**自证五项**（任何一项不过就把结论写成 ✗，并在首行给出
「已写出新文件，但自证发现问题 —— 请不要直接使用这个文件」；文件保留，方便对照排查）：

1. 元件总数与源文件一致；
2. 根级 `Name`（base64）逐字节相同——模型名没有被改掉；
3. `Connection` 条数与源文件一致——没有把连线搞丢；
4. 全部参数回读一致（不只是被改的那几个）；
5. 行级 diff 完全落在被修改的元件块内，且行数等于改动数。

真实案例（`D:\PLECS4.7.5\projects\双向DCDC.plecs`，改两个 PID 的 `kp` / `ki`）：

```
新文件：C:\Users\21567\AppData\Local\Temp\dcdc_patched_e2e.plecs

改动明细：
  Continuous PID
Controller1.kp：0.295160 → 0.0731
  Continuous PID\nController.ki：1.8663 → 2.5

自证（重新解析新文件逐项对账）：
  ✓ 元件数 49 与源文件一致
  ✓ 根级 Name（base64）逐字节相同，模型名未变
  ✓ 连线数 33 与源文件一致
  ✓ 全部 107 个参数回读一致（含本次 2 处改动）
  ✓ 变化 2 行，全部落在被修改的元件块内（第 593 行、第 1175 行）
```

再用**另一个独立解析器**（`plecs_inspect_schematic`，它只读文件、不共享上面的写入代码）
交叉核对同一个输出文件，确认 `Continuous PID\nController1` 的 `kp=0.0731`、
`Continuous PID\nController` 的 `ki=2.5`，元件数与连线数与源文件一致。

#### 元件名里的换行：两种写法都认

`.plecs` 文件把元件名里的换行写成字面 `\n` 两个字符，
而 XML-RPC（`get_component` / `set_component_parameters`）给的是**真换行**。
同一个元件因此有两种写法：

```python
"Continuous PID\nController1"     # 真换行：来自 RPC
"Continuous PID\\nController1"    # 字面 \n：来自 .plecs 文件
```

`_match_component_name` 两种都试，并且**产出完全相同的文件**（测试里逐字节比对过）。
路径分隔符仍然会被拒绝（`双向DCDC/R1` → 「参数无效」），
但判定条件从「含反斜杠」收紧成「反斜杠后面不是 n」——
否则 `Continuous PID\nController1` 会被自己的换行写法误伤。

#### 写盘 ≠ 生效

工具**不会**替你 `plecs.load`，报告末尾固定给出下一步：

- PLECS 内存里仍是旧参数，要重新载入才生效：`plecs_open_model(model_file=..., confirm_open=True)`；
- 新文件的根级 `Name` 保持原样，所以载入后 PLECS 里显示的仍是原模型名——
  原模型还开着的话建议先关掉，避免两个同名模型混淆。

### 15.4 `analyze_waveform(channel=...)`：按名字选通道

新增可选参数 `channel`：给定时**按名解析并覆盖 `channel_index`**，数值算法一个字没改。

匹配规则（不区分大小写、忽略首尾空白）：

| 规则 | 例子 | 结果 |
|---|---|---|
| 与通道 `source` 完全相等 | `channel="Am1"` | 命中 Ammeter 1 那一路 |
| 与通道 `component` 完全相等 | `channel="Out1"` | 命中 Output 元件 1 所在通道 |
| 与 `quantity` 完全相等且**唯一** | `channel="电流"` | 只有一路电流时命中 |
| 同名多路 | 两路都是「电压」 | 报错 + 列出全部候选，让人自己选 |
| 找不到 | `channel="Am9"` | 报错 + 列出当前全部通道 |

刻意**不做**模糊/前缀匹配：多通道模型上模糊命中会悄悄分析错通道，
比直接报错难发现得多。

真实输出（本机，历史记录 `buck_20261106_180938`）：

```text
模型：buck_20261106_180938
分析通道：1（电压, V；来源 BUCK_Vm1）
通道选择：按名 'BUCK_Vm1' 命中通道 1
单位：V（下列数值均为此单位）
数据来源：启动恢复（run_20261106_181130_dcd4c1）

【稳态分析】
平均值（采样点算术平均）：11.970074
...
```

与按 `channel_index=0` 分析的结果相比，**除 `通道选择：` 那一行外逐行相同**（测试里断言过）。

**旧记录就地补算**：V7.3 之前保存的 `latest_simulation.json` 没有 `channels` 字段
（本机那份就是）。按名查询时先按需补算一次语义（只解析 `.plecs`，不碰 PLECS），
补算成功就写回内存数据；失败则记一个 `channel_meta_note` 作为「已试过」的标记，
不重复解析，并如实回「没有通道语义，请改用 `channel_index`」。

### 15.5 整定引擎：指标通道由语义决定

V3.3 时代 `metrics.analyse` 把通道号写死成常量：`I_CH=0`、`V_CH=1`、`LV_CH=2`
（ch0 电感电流、ch1 高压母线、ch2 低压侧）。换一个接线顺序不同的模型，
整定就会对着错的物理量调参，而且**看起来一切正常**。

本版加了两级解耦：

```python
# agent/tuning/metrics.py
def resolve_channels(run: dict) -> tuple[dict, list[str]]: ...
def analyse(run: dict, goals: Goals | None = None,
            channel_map: dict | None = None) -> dict: ...
```

| 情况 | 映射 | 说明 |
|---|---|---|
| 语义完整且电流通道唯一 | `i_ch` 按语义修正 | 与硬编码不同才写「电流通道按语义修正：ch0 → ch1」 |
| 电压通道 | 优先沿用 `V_CH` | 语义只能区分「电流/电压」，分不出高压母线 vs 低压侧，所以不擅自改判 |
| 语义缺失 / 条数与通道数不符 / 没有电流也没有电压 | 空映射 → 退回硬编码 | 说明里写清原因，**绝不静默猜测** |
| `channel_map` 里的索引越界或不是 int | 单个键退回硬编码 | 只退那一项，不整车放弃 |

引擎侧（`agent/tuning/engine.py`）：

- `_simulate` 拿到仿真结果后调 `resolve_channels(run)`，结果存 `self._channel_map` /
  `self._channel_notes`，之后每次 `analyse` 都带着这份映射；
- 结果字典新增 `channel_map` / `channel_notes`，报告里固定有一行
  `_channel_mapping_text()`：

```text
指标通道：ch0=电感电流 iL，ch1=母线电压 VHV，ch2=低压侧 Vl；通道已由仿真数据的通道语义（.plecs 证据链）核对。
```

语义不可用时同一行会写「通道语义不可用，按 V3.3 硬编码读取」，并把
`resolve_channels` 给出的原因附在括号里——用户能一眼看出这次结果是「核对过」还是「按老约定猜的」。

### 15.6 工具清单（16 个）

`MCP.list_tools()` 实测返回 16 个（`sorted`，与本文档一致）：

| # | 工具 | 引入版本 | 是否改变状态 |
|---|---|---|---|
| 1 | `get_component` | V2 | 只读 |
| 2 | `set_component_parameters` | V2 | 改 PLECS 内存 |
| 3 | `simulate_model` | V1 | 新建仿真数据 / 写 `results/` |
| 4 | `analyze_waveform` | V1（V7.3 带语义、V7.4 可按名） | 只读 |
| 5 | `list_simulation_runs` | V1 | 只读 |
| 6 | `load_simulation_run` | V1 | 只改内存 |
| 7 | `plot_waveform` | V1 | 写 PNG |
| 8 | `plecs_inspect_schematic` | V7.0 | 只读文件 |
| 9 | `plecs_screenshot` | V7.0 | 只写 PNG |
| 10 | `plecs_theory_pi` | V7.0 | 纯函数 |
| 11 | `plecs_build_topology` | V7.1 | 只写新文件 |
| 12 | `plecs_open_model` | V7.1 | 会切换 PLECS 当前文档 |
| 13 | `plecs_tune_pi` | V7.2 | 改参数 + 仿真 + 写结果 |
| 14 | `plecs_model_status` | **V7.4** | 只读（`statistics`） |
| 15 | `plecs_patch_model` | **V7.4** | **只写新文件** |
| 16 | `plecs_build_circuit` | **V7.5** | **只写新文件** |

### 15.7 验证记录（`test/v74_model_ops_test.py`）

全程不碰真实 PLECS：`proxy` 换成只实现 `statistics()` 的假对象（其余 RPC 一律断言失败），
参数落盘只写临时目录里的副本，源模型逐字节比对未被改动。
**88 项断言全部通过。**

| 组 | 覆盖内容 |
|---|---|
| 0 | 16 个工具注册齐全，旧工具没被顶掉 |
| 1 | `plecs_model_status`：RPC 清单 / 库模型标注 / 单模型通道语义 / `statistics` 抛错时降级并说明 |
| 2 | `_resolve_model_file` 先扫目录、再问 `statistics`，PLECS 未启动时行为不变 |
| 3 | `plecs_patch_model`：改动落盘、自证五项、`overwrite` 未授权拒绝、源与输出同文件拒绝、元件/参数名不存在拒绝、非法值拒绝 |
| 3.5 | PID 元件名的两种换行写法互认，且产出**逐字节相同**的文件；带路径前缀仍被拒 |
| 4 | `analyze_waveform(channel=...)`：命中 / 大小写 / 物理量唯一 / 歧义 / 未命中 / 空名 / 无通道语义 / 旧记录就地补算；按名与按索引逐行一致 |
| 5 | `metrics.resolve_channels` 五种输入；`analyse` 的 `channel_map` 生效与越界退回；`engine` 的 `_channel_map` / 报告文案 |

真实模型端到端（写盘类，只写临时目录）：

- `plecs_patch_model(双向DCDC.plecs, {PID.ki: 2.5, pid1.kp: 0.0731})` → 自证五项全过（49 元件 / 33 连线 / 107 参数 / 2 行变化）；
- 用 `plecs_inspect_schematic` 独立复核输出文件，参数与拓扑一致；
- `plecs_model_status()` 与 `plecs_model_status("双向DCDC")` 均为本机真实输出。

回归：`v70` 31 项、`v71` 51 项、`v72` 60 项、`v73` 75 项全通过；
`python -m py_compile` 对 `server/mcp_server.py`、`agent/tuning/{metrics,engine}.py` 无告警。

### 15.8 已知限制

1. **`plecs_patch_model` 默认不改原件**：这是安全取舍。想「就地生效」得自己把
   `output_file` 指到别处、确认后再替换原文件——工具不会替你覆盖。
2. **只校验文件结构，不做 PLECS 侧验收**：自证是「重新解析文件 + 行级 diff」，
   能保证格式与数值正确，但「PLECS 能否载入并仿真」仍需
   `plecs_open_model` → 看 `Diagnostics`。本版没有自动做这一步（会切换用户当前文档）。
3. **`plecs_model_status` 依赖 PLECS 提供 `statistics`**：4.7 实测可用；
   更老的版本会走磁盘扫描降级路径，此时**看不到「是否已载入」**，只看得到文件。
4. **通道名只覆盖顶层 Output**：语义来自 §14.2 那条链，作用域内的 Scope 曲线、
   子系统内部信号仍然没有名字，`channel=` 也选不到它们。
5. **`channel=` 只做了 `analyze_waveform`**：`plot_waveform` 仍只接受 `channel_index`
   （它的标题/纵轴已经会带语义，按名选图留到下一版）。
6. **整定引擎只按「电流/电压」纠偏**：`resolve_channels` 分不出高压母线 vs 低压侧，
   电压通道沿用 `V_CH`。要区分得靠模型里更明确的标注（例如专用测量元件命名约定），
   目前没有这类约定。


---

## 16. V7.5：通用电路搭建 + 效率指标

V7.4 的能力图里有两项还靠专用实现，V7.5 把它们补成通用能力：

| 图里的项 | V7.4 的状态 | V7.5 的做法 |
|---|---|---|
| ① 搭电路 | 只有 `plecs_build_topology`（BUCK 专用，参数就那 6 个） | 新增 **`plecs_build_circuit`**：拓扑由调用方用「元件清单 + 连接表」描述 |
| ④ 效率 | 完全没有（只有 `PowerMeter` 的通道语义） | `analyze_waveform(efficiency=...)`：Pin / Pout / η / 损耗 |

新模块 `agent/plecs/circuit_builder.py`（≈1150 行）**只做编排**，
渲染与落盘分别复用 `component_placer` / `component_wirer` / `topology_builder`，
不重写任何一套已有逻辑——两套渲染代码迟早会漂移。

### 16.1 `plecs_build_circuit`：输入怎么写

`parts`（元件）三种写法都认：

```python
{"type": "Resistor", "name": "R1", "x": 100, "y": 200,
 "rotation": 0, "flipped": "off", "parameters": {"R": "10"}}
"Resistor:R1:100:200"                 # 第 5 段可选 rotation
"Resistor:R1:100:200:90"
["Resistor", "R1", 100, 200]          # 元组/列表按位置
```

**省略 `x` / `y` 时自动布局**：按功能区从上到下排（间距统一 300×200，
BUCK 布局的实测安全值——间距太密时 PLECS 会把连线压在元件符号上，载入报
`Cannot create connection`）：

- 顶部「控制带」：控制/信号类元件（Sum、PID/Reference、比较器、发生器、
  常量、阶跃、From/Goto 等）按信号流从左到右排；
- 中部「功率带」：电阻/电容/电感/开关/电源等按网格排；
- 底部「测量带」：电压表/电流表/示波器/Output 单独一排。

并自动避开模板模型里已有元件的坐标。坐标只给一半会直接报错，不猜。

### 功率级布局规范（V8.5，源码见 `plecs/power_layout.py`）

这些规则是单相全桥功率回路反复返工后固化下来的，生成前先定朝向、再摆坐标、
最后布线：

- **横向 L/R 串接用 `left`**（1 左、2 右）。用 `right` 会把端口镜像，
  L1.2 跑到左边、RL1.1 跑到右边，连线直接穿过两个符号。
- **母线源 `DCVoltageSource` 用 `down + flipped on`**，+ 在顶部接母线正；
  `flipped off` 会把 + 镜像到下方，等于反接。
- **电容 `Capacitor` 用 `down + flipped on`**，+ 在上。
- **电压表 `Voltmeter` 用 `up + flipped off`**：1 上、2 下、3 信号在右；
  用 `down` 时信号端口在左，接右侧 Out 会穿过圆圈。
- **接地 `Ground` 用 `up`**；**MOSFET 用 `up + off`**（漏极在上、源极在下）。
- 梯状布局：上下母线轨、双桥臂竖直、两中点故意错层、右中点经专用竖直通道
  接到 NEUTRAL 轨，电容组竖挂在 LINE/NEUTRAL 之间，负载与电压表在最右。

`plecs_build_circuit` 会对省略 `rotation`/`flipped` 的元件自动套用上述规范；
构建完成后自动跑 `validate_layout`（朝向 / 折点落框 / 斜线 / 穿本体），
也可以用 `plecs_power_layout_check` 单独检查任意 `.plecs`。

`links`（连线）三种写法：

```python
{"a": "L1", "pa": 2, "b": "C1", "pb": 1}      # 也认 component_a/port_a/...
"L1:2-C1:1"                                    # 元件名含 `-` 时请用 dict
{"net": "VOUT", "terminals": [["L1", 2], ["C1", 1], ["R1", 1]]}
```

网络式那条是关键：**PLECS 里同一个端子只能属于一条 `Connection`**
（V7.1 实测：重复会报 `Cannot create connection to terminal N`）。
所以「一个网络 3 个端子」必须写成「1 条 `Connection` + N-1 个 `Branch`」。
网络式写法由工具自动转换；用两端式写法把同一端子写两次则直接报错并给出改法。

### 16.1.1 多分支走线：嵌套成一条主干（V7.5 新增）

`branches` 的每一项都支持带自己的 `waypoints`。**只要每个分支都带折点**，
生成器就会把它们渲染成 `BUCK.plecs` 那样的**嵌套** `Branch` 链：父 `Branch`
的 `Points` 是主干前缀，子 `Branch` 在其终点继续延伸，元件像路灯一样挂在
沿途各点上 —— 整条网络**只画一条线**。

判据在 `component_wirer._is_branch_chain`：所有分支都有折点 → 嵌套；
否则维持原来的平铺写法（对没给折点的旧调用完全向后兼容）。

**`Points` 支持多点折点，用分号分隔**（V7.5 实测，依据 `BUCK.plecs` 第 1513 行
`Points [720, 875; 720, 795]`）：`_format_points` 把 `[(x1,y1),(x2,y2)]` 渲染成
`[x1, y1; x2, y2]`。这一点很关键 —— 只有单点时你无法指定「先横后竖」还是
「先竖后横」，PLECS 会自己挑，常常挑出横穿元件的那一种；给出两段折点就把
方向钉死了。同步 Buck 的 PWM→S1 驱动线正是靠 `Points [126, 88; 165, 88]`
（先上抬、再右行）才避免从 INV 符号中间穿过去。

**控制线（`Type Signal`）的走线原则**（V7.5 实测）：功率主干优先占据一条水平
通道，信号线走独立的竖直通道去碰栅极。MOSFET 的几何固定为「漏极在上、栅极在
中、源极在下」（`MosfetWithDiode` 竖放时 `:1 = −19`、`:3 = ±0`、`:2 = +21`），
所以高边管栅极必然落在漏极母线（VBUS）**下方** —— 驱动信号从上方来就**必须**
跨越这条母线一次。这是拓扑决定的，不是折点没调好：与其反复挪折点，不如把
这两次跨越集中到相邻的两条竖直通道上，看起来就是一组控制总线跨过功率线，
符合常规画法。

### 16.1.2 连线几何必须严格正交（V7.5 实测，血泪教训）

**症状**：模型能打开、能仿真、截图也完全正常，但用户**一拖动元件**就弹出：

```
Uncaught PLECS Exception: Implementation error:
cannot determine the start point of connection segment 2.
Save your model under a different name and restart PLECS.
```

**根因**：PLECS 渲染连线时会把斜线段**悄悄纠正**成「先横后竖」或「先竖后横」，
所以屏幕上看不出任何异常；但文件里保存的 `Points` 仍是斜的，几何信息不完整。
一旦用户拖动元件，PLECS 要重算连接几何，找不到 `segment 2` 的起点 → 断言失败。

**判据（唯一可靠的自检方法）**：把每条 `Connection` 展开成折线

```
Src 端子 → 各层 Branch 的 Points → Dst 端子
```

相邻两点**必须共享 x 或共享 y**（线段严格水平或竖直）。任一不满足即违规。

三类实际踩过的坑（都在 `sync_buck.plecs` 上出现过）：

| # | 症状 | 原因 | 修法 |
|---|---|---|---|
| 1 | `Points [126, 88]` 从端子 `(130,110)` 出发 | x、y 同时变（斜线） | 首点 x 必须等于端子 x：`[130, 88]` |
| 2 | `Points [320, 201]` → `S2.1 (290, 209)` | 折点到端子 x、y 都不同 | 补一个点让父终点与端子共线：`[320, 201; 320, 209]` |
| 3 | `Vm1.3` → `Out1.1` **完全没有 Points** | 直连只在该两端共线时才合法；`(685,228)` → `(770,130)` 是斜的 | 补折点 `Points [685, 130]` |

**特别注意**：`Points` 里出现「无法与端子共线」的值时，PLECS **不会报错**，
只是渲染时兜底 —— 这就是它极难被发现的原因。**不要用"截图看着对"当验证。**

**工具**：`server\check_connection_geometry.py`

```powershell
python check_connection_geometry.py <model.plecs>
# 退出码 0 = 全部正交；1 = 存在斜线（会列出每条连接的第几段）
```

检查器靠 `TERMINAL_OFFSETS` 表把端子号换算成绝对坐标（相对元件 `Position` 的
偏移）。该表由 `sync_buck.plecs` 三条功率主干与 `BUCK.plecs` 官方样本实测校准，
**已验证在 `BUCK.plecs` 上零误报**；遇到表里没有的类型/方向组合时只输出 WARN，
绝不猜一个值蒙混过去。

实测偏移（`Position` 为元件中心）：

| 元件 | Direction | Flipped | 端子偏移 |
|---|---|---|---|
| `DCVoltageSource` | up | off | 1:`(0,−84)` 2:`(0,+4)` |
| `MosfetWithDiode` | up | off | 1:`(0,−19)` 2:`(0,+21)` 3:`(−29,0)` |
| `Inductor` | right | off | 1:`(−27,0)` 2:`(+27,0)` |
| `Capacitor` | down | on | 1:`(0,−24)` 2:`(0,+11)` |
| `Resistor` | down | on | 1:`(0,−19)` 2:`(0,+16)` |
| `Voltmeter` | down | on | 1:`(0,−14)` 2:`(0,+21)` 3:`(−15,0)` |
| `Ground` | right | off | 1:`(0,0)` |
| `PulseGenerator` | right | off | 1:`(+20,0)` |
| `Function` | right | off | 1:`(−25,0)` 2:`(+25,0)` |
| `Output` | right | off | 1:`(−10,0)` |

注意 `MosfetWithDiode` 的 `:1`/`:2` 是 **−19/+21 不对称**（不是 ±20），
按对称假设写会差 1~2 单位，直接制造斜线。

反例（V7.5 实测）：把分支**平铺**在同一层（每个 `Branch` 各自从源端子出发），
PLECS 会给每个目标单独画一条「先竖后横」的折线。同步 Buck 的 PGND 有
`V1:2 / S2:2 / C1:2 / R1:2 / Vm1:2 / GND:1` 六个端子，平铺时被画成 **5 条平行线**，
这正是"走线又丑又复杂"的根因；改成嵌套后只剩**一条**水平主干。

写法（主干 `y=249`，元件端子都落在这条线上）：

```python
{"a": "V1", "pa": 2, "b": "GND", "pb": 1,
 "waypoints": [[200, 249]],                        # 顶层 Points：主干到第一个分叉点
 "branches": [
     {"component": "S2",  "port": 2, "waypoints": [[290, 249]]},
     {"component": "C1",  "port": 2, "waypoints": [[520, 249]]},
     {"component": "R1",  "port": 2, "waypoints": [[610, 249]]},
     {"component": "Vm1", "port": 2, "waypoints": [[700, 249]]},
 ]}
```

落盘后是逐层嵌套的 `Branch`，最深处才是终点：

```text
Points        [200, 249]
Branch { Points [290, 249]
  Branch { Points [520, 249]
    Branch { Points [610, 249]
      Branch { Points [700, 249]  DstComponent "Vm1" }
      Branch { DstComponent "R1" } }
    Branch { DstComponent "C1" } }
  Branch { DstComponent "S2" } }
Branch { DstComponent "GND" }
```

**坐标要按实测端子偏移反推**，让主干上的折点与各元件端子同 y。同步 Buck
（PLECS 4.7 + `rotation=270`/`rotation=90 + flipped=on`）实测偏移：

| 元件 | 端子偏移（相对 `Position`） |
|---|---|
| `DCVoltageSource` (rot=270) | `:1 = −29`、`:2 = +4`（跨度仅 33） |
| `MosfetWithDiode` (rot=270) | `:1(D) = −19`、`:2(S) = +21` |
| `Inductor` (rot=0) | 左右各 `±27` |
| `Capacitor` (rot=90, flipped=on) | `:1 = −24`、`:2 = +11` |
| `Resistor` (rot=90, flipped=on) | `:1 = −19`、`:2 = +21` |
| `Voltmeter` (rot=90, flipped=on) | `:1 = −14`、`:2 = +21` |

跨度不一致（Cap 35 / Res 39）时，把**多数派**对齐到主干，剩下那一个靠
`Branch` 到端子的那一小段竖线吸收——因为嵌套后它只是一段 4~5 单位的短线，
不再是横贯全图的平行线。

### 16.2 校验：证据链，不猜

写盘**之前**全部校验完，任一项不通过就一个字节都不写：

| 校验 | 依据 | 报错时给什么 |
|---|---|---|
| 元件类型是否真实 | `mine_templates` 扫描真实 `.plecs` | 扫描了多少个模型、缺哪个类型 |
| 端子号是否真实 | 同类型元件在真实连线里的端子（`component_terminals`） | 该类型**可用端子列表** + 证据来源文件与元件 |
| 参数名是否真实 | 模板元件的 `Parameter` 列表 | 可用参数名列表 |
| 元件名是否重复 | 模板模型里已有名字 ∪ 本次清单 | 直接拒绝重名 |
| 连线两端是否存在 | 本次新增元件 ∪ 模板已有元件 | 两边的名字都列出来 |
| 端子是否被重复引用 | 全表统计 | 指出哪几个端子 + 网络式改法 |
| `rotation` / 坐标 / `flipped` | 固定值域 | 列出合法取值 |

真实报错（本机捕获）：

```text
T1(Resistor) 没有端子 [7]：真实模型的证据里该类型可用端子 [1, 2]（来源 BUCK.plecs / R1）
```

```text
这些端子在连接表里被引用了不止一次：X1:1。PLECS 里同一端子只能属于一条 Connection
（重复会报 Cannot create connection to terminal N）。请改成网络式写法
{"net": "网络名", "terminals": [["元件", 端子], ...]}，本工具会自动把多余端子写成 Branch。
```

### 16.3 写完自证六项

重新解析输出文件逐项对账（`CircuitBuild.checks`）：

1. 元件总数 = 原元件数（`blank_canvas` 时为 0）+ 本次新增数；
2. 新增元件全部按名可查；
3. 每个元件的类型 / 坐标 / 参数与请求一致（数值按 float 比，`50` 与 `50.0` 视为相同）；
4. `Connection` 条数 = 原条数 + 本次新增条数；
5. 每条连线的端子对**真的在同一个网络里**（对每条 `Connection` 做并查集，
   `Branch` 的分支目标也逐个核）；
6. 模板模型字节未被改动。

`verify=True`（默认）时任一项不符就报错并删除半成品（只删本次新建的文件，
`overwrite=True` 覆盖已有文件时保留并明确告知）；`verify=False` 时保留文件、
把失败项写进报告。

顶层 `Output` 元件会自动在根级补 `Terminal { Type Output }` 声明
（缺了它 PLECS 会「仿真成功但返回空波形」），视口也会对齐到新电路。

### 16.4 真实输出（本机捕获）

```text
模板模型：D:\PLECS4.7.5\projects\BUCK.plecs
新模型名：basic
元件（2 个）
   1. V75_R1 <Resistor> @(230, 1110) rotation=0 flipped=off —— R=15
   2. V75_C1 <Capacitor> @(530, 1110) rotation=0 flipped=off —— C=1e-6
连线（1 条 Connection）
   1. V75_R1:1 — V75_C1:1（Wire）

输出文件：C:\...\Temp\v75_circuit_xxx\basic.plecs
已写入元件 2 个、Connection 1 条（其中 Wire 1 / Signal 0）

自证（6 项）
  [通过] 元件总数 37
  [通过] 新增元件全部落盘
  [通过] 元件类型/坐标/参数
  [通过] 连线条数 21
  [通过] 连线端子对同网
  [通过] 模板模型未被改动
```

（两个元件没给坐标，自动排在模板已有内容下方 `y≈1110`；元件数与连线数
是「原有 + 新增」，所以 37 / 21 而不是 2 / 1。）

网络式写法生成的 `Connection` 长这样（`Branch` 就是分支端子）：

```text
Connection {
      Type          Wire
      SrcComponent  "N1"
      SrcTerminal   1
      Branch {
        DstComponent  "N2"
        DstTerminal   1
      }
      Branch {
        DstComponent  "N3"
        DstTerminal   1
      }
    }
```

### 16.5 `analyze_waveform(efficiency=...)`：效率

效率**不猜通道**：必须显式点名哪个通道是 Vin / Iin / Vout / Iout
（或直接给两个功率通道）。挑错一对通道会算出一个「看着合理、其实算的是别处功率」的数值，
比不给更危险。

| 写法 | 例子 | 说明 |
|---|---|---|
| 角色式（V×I） | `efficiency="vin=Vm1,iin=Am1,vout=Vm2,iout=Am2"` | 四段都要有 |
| 角色式（功率） | `efficiency="pin=Wm1,pout=Wm2"` | 通道本身是功率（W） |
| 位置式 | `efficiency="2,3,0,1"` | 依次是 vin, iin, vout, iout |
| 位置式（通道名） | `efficiency="Vm1,Am1,Vm2,Am2"` | 每段可以是索引或名字 |

真实输出（Vin=24 V / Iin=5 A / Vout=12 V / Iout=9.6 A）：

```text
【效率分析】
稳态窗口：0.007900 s ～ 0.009900 s（时间加权平均，梯形积分）
输入电压（通道 1，电压, V；来源 Vm1）：24.000000
输入电流（通道 2，电流, A；来源 Am1）：5.000000
输出电压（通道 3，电压, V；来源 Vm2）：12.000000
输出电流（通道 4，电流, A；来源 Am2）：9.600000
输入功率 Pin：120.000000
输出功率 Pout：115.200000
效率 η（Pout/Pin×100）：96.0000 %
损耗 Ploss（Pin-Pout）：4.800000
说明：效率按稳态窗口内的平均功率比计算，不含启动瞬态；纹波与谐波的影响已包含在时间加权平均里。
```

几点语义：

- **数值行一个字都没改**：`【效率分析】` 只是追加在报告末尾的块，
  `agent/tuning/engine.py` 依赖的那些前缀行原样保留（测试里逐行断言过）；
- 通道单位与角色不符（例如把电流通道填成 `vout`）时会追加
  `注意：... 的通道单位是 A，该角色应为 V（请确认通道是否选对）`，但**不阻止**计算；
- `Pin` 接近 0 时写「效率无法计算（输入功率接近 0）」，不输出 `inf`；
- 功率为负时提示「该侧功率方向与角色假设相反」；
- 不给 `efficiency` 时，只要通道语义里有 2 个电压 + 2 个电流（或 2 个功率）通道，
  报告末尾会列出候选与两种写法，但**不会替调用方挑**：

```text
【效率（本次未计算）】
检测到 2 个电压通道、2 个电流通道、0 个功率通道。本工具不会替你猜哪一路是输入侧、
哪一路是输出侧，要算效率请显式点名：
  efficiency="vin=<通道名>,iin=<通道名>,vout=<通道名>,iout=<通道名>"（电压×电流）
候选：通道 1（电压, V；来源 Vm1）；通道 3（电压, V；来源 Vm2）；通道 2（电流, A；来源 Am1）；通道 4（电流, A；来源 Am2）
```

### 16.6 验证记录（`test/v75_circuit_ops_test.py`）

全程不碰真实 PLECS：`proxy` 换成「任何 RPC 都断言失败」的假对象；
所有输出写到临时目录，模板模型（`BUCK.plecs`）只读并逐字节比对未变。
**55 项断言全部通过。**

| 组 | 覆盖内容 |
|---|---|
| 0 | 16 个工具注册齐全，`plecs_build_circuit` 在列，旧工具没被顶掉 |
| 1 | `plan_circuit` 九类拒绝：未知类型 / 端子无证据 / 参数名不存在 / 重名 / 端子重复引用 / 连线引用不存在的元件 / 坐标只给一半 / `rotation` 非法 / `parts` 为空；且**一个文件都不产生** |
| 2 | `build_circuit` 端到端：自证六项、模板字节未变、参数与坐标落盘、端子同网、网络式生成 `Branch`、只有元件也能写、`blank_canvas` 保留仿真设置、输出已存在拒绝覆盖、空白画布模板可用 |
| 3 | MCP 工具层：成功报告与下一步、端子无证据时报出可用端子且不留半成品、`parts` 为空拒绝、拒绝覆盖模板自身 |
| 4 | 效率：角色式 / 位置式（索引与通道名）/ 功率通道三种都算出 96%；Pin/Pout/损耗；通道名写错时列候选；角色拼错报可用角色；段数不够、索引越界报错；未给参数时只列候选；**原有数值行逐行未变**；单通道模型不冒出效率提示 |

回归：`v70` 31 项、`v71` 51 项、`v72` 60 项、`v73` 75 项、`v74` 88 项全通过
（`v71`/`v72`/`v73`/`v74` 里「工具总数」断言已同步为 16）。

### 16.7 已知限制

1. **元件类型必须有证据**：`mine_templates` 会扫 `D:\PLECS4.7.5` 与 `D:\PLECS4.8.2`
   下的真实模型（见 §0 的模板根清单），
   找不到某个类型（或该类型没有任何端子证据）就拒绝生成。缺证据时用
   `template_models` 指定一个含该类型的真实模型即可——工具不会凭空编造元件块。
2. **自动布局按功能区排**：控制模块按信号流集中在顶部控制带、功率器件居中、
   测量元件在底部（间距 300×200，避开已有坐标），不计算折点
   （走线交给 PLECS 自动路由）。要精确控制就显式给 `x`/`y`。
3. **只写顶层元件**：子系统（Subsystem）内部的元件不在范围内
   （与 `plecs_patch_model` 的边界一致，用 `plecs_inspect_schematic` 可确认层级）。
4. **不做 PLECS 侧验收**：`plecs_build_circuit` 只保证文件结构、参数与网络正确，
   「PLECS 能否载入并仿真」仍需 `plecs_open_model` → `plecs_simulate`
   （本版不自动做这一步，因为它会切换用户当前文档）。
5. **效率只是平均功率比**：按稳态窗口的时间加权平均算 `Pout/Pin`，
   不做逐周期效率、不做损耗分解（开关损耗 / 导通损耗 / 磁芯损耗分开）；
   需要这些得靠 PLECS 自己的损耗测量元件与更细的窗口。
6. **新工具要重启才可见**：MCP Server 是长驻进程，V7.5 的两个能力
   （新工具 + `analyze_waveform` 新参数）都要**重启 Server / Agent 后**才会出现在工具清单里。



