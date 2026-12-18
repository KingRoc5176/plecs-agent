# PLECS Agent

把 **PLECS** 接进你的 AI Agent：一个 **MCP Server**（21 个工具）+ 一个 **Agent CLI**。

自然语言 → LLM 选工具 → 真实 PLECS 仿真 → 波形分析 → 双闭环 PI 整定 → 结构化回答。

- 协议：Model Context Protocol（stdio），任何支持自定义 MCP Server 的客户端都能接：
  Codex CLI、Cline、Cursor、Claude Desktop、Windsurf……
- 平台：Windows 10/11（`plecs_screenshot` 依赖 pywin32；其余能力是纯 Python）
- PLECS：4.7.5 / 4.8.2 实测通过（通过 PLECS 自带的 XML-RPC 接口，默认端口 1080）
- 许可：MIT

> 详细的版本历史、每项能力的设计与实测记录在 [`agent/README.md`](agent/README.md)，
> 本文件只讲「怎么装、怎么接、怎么用」。

---

## 1. 它有什么

| 能力 | 入口 | 说明 |
|---|---|---|
| 读写仿真模型 | `get_component` / `set_component_parameters` / `plecs_patch_model` | 读参数、改参数（只改内存或写新文件，绝不覆盖源文件） |
| 仿真与波形 | `simulate_model` / `analyze_waveform` / `plot_waveform` | 平均/有效值/纹波、瞬态指标、稳态分析、效率 |
| 仿真历史 | `list_simulation_runs` / `load_simulation_run` | 每次仿真独立归档，可回看 |
| 看图 / 查图 | `plecs_inspect_schematic` / `plecs_lint_schematic` / `plecs_style_schematic` / `plecs_screenshot` | 解析 .plecs、查几何缺陷、查排版风格、截窗口 |
| 画电路 | `plecs_build_topology` / `plecs_build_circuit` / `plecs_connect` | 生成开环 BUCK、按清单搭任意电路、批量连线 |
| 模型操作 | `plecs_open_model` / `plecs_model_status` | 载入模型、看当前打开了什么 |
| 布局与清理 | `plecs_power_layout_check` / `plecs_cleanup` | 按功率级排版规范检查、清理中间版本文件 |
| PI 整定 | `plecs_theory_pi` / `plecs_tune_pi` | 小信号公式算初值 → 真实仿真闭环迭代整定 |

除 `plecs_tune_pi` 的完整整定之外，所有 MCP 工具都**不需要 LLM API Key**；
只有 `plecs_tune_pi` 的完整整定与 Agent CLI（`plecs-agent "..."`）需要。

---

## 2. 环境要求

| 项 | 要求 |
|---|---|
| 操作系统 | Windows 10/11（64 位） |
| Python | 3.10 及以上（本机在 3.14 上实测） |
| PLECS | 4.7.5 或 4.8.2，**启动后打开 XML-RPC Server**（默认 `localhost:1080`） |
| MCP 客户端 | Codex CLI / Cline / Cursor / Claude Desktop / Windsurf 等任一 |
| LLM API Key | 可选。OpenAI 兼容接口（默认 DeepSeek），只有 Agent CLI 与 `plecs_tune_pi` 需要 |

打开 PLECS 的 XML-RPC：PLECS 菜单 → Simulation → Simulation Parameters / Preferences
→ 勾选 XML-RPC Server（端口 1080）。换端口就设环境变量 `PLECS_RPC_PORT`。

---

## 3. 安装（二选一）

### 方式 A：git clone（推荐，功能最全）

```bat
git clone <你的仓库地址> D:\PLECS_AGENT
cd /d D:\PLECS_AGENT
pip install -r requirements.txt
copy .env.example .env
python -m agent.mcp_config --install codex
```

最后一条命令把 MCP 配置直接写进客户端（把 `codex` 换成 `cline` / `cursor` / `claude` 即可）。

> 目录名建议保持 `PLECS_AGENT`：迁移回归测试会核对仓库根目录名，其它功能对目录名无要求。

### 方式 B：pip 安装成包（任意目录，一条命令）

```bat
pip install "git+https://<你的仓库地址>.git"
```

装完得到 3 条命令：

| 命令 | 作用 |
|---|---|
| `plecs-agent-mcp` | MCP Server（在 MCP 客户端里直接当 `command` 用，不需要参数） |
| `plecs-agent` | 自然语言命令行：`plecs-agent "加载BUCK模型并仿真，分析输出纹波"` |
| `plecs-agent-config` | 打印给队友粘贴的 MCP 配置（`--format json` / `toml`） |

pip 安装形态下：仿真产物默认落在 `~/.plecs-agent/results`，
`.env` 默认到 `~/.plecs-agent/.env` 找（也可用 `PLECS_AGENT_ENV_FILE` 指定）。

---

## 4. 接入你自己的 Agent（MCP 客户端）

不用手抄路径，一条命令打印现成配置：

```bat
python -m agent.mcp_config
:: pip 安装后：
plecs-agent-config
```

会同时打印两份：**JSON**（Cline / Cursor / Claude Desktop / Windsurf）和
**TOML**（Codex CLI）。复制粘贴即可。

更省事：**直接写进客户端配置文件**，不用复制粘贴、也不用找文件：

```bat
python -m agent.mcp_config --install codex    :: ~/.codex/config.toml
python -m agent.mcp_config --install cline    :: cline_mcp_settings.json
python -m agent.mcp_config --install cursor   :: ~/.cursor/mcp.json
python -m agent.mcp_config --install claude   :: claude_desktop_config.json
```

- 写之前自动备份为 `<原文件名>.bak-plecs-agent`；
- 已有同名服务段会**整段替换**（重复执行结果一致，不会越写越长）；
- 同一文件里的其它 MCP 服务原样保留；
- 写完**重启客户端**即可，然后让它执行 `plecs_model_status` 验证。

### 4.1 Codex CLI（`~/.codex/config.toml`）

```toml
[mcp_servers.plecs-agent]
command = 'D:\Python\python.exe'
args = ['D:\PLECS_AGENT\agent\mcp_launcher.py', 'D:\PLECS_AGENT\server\mcp_server.py']
cwd = 'D:\PLECS_AGENT'
startup_timeout_sec = 120.0
tool_timeout_sec = 1800.0

[mcp_servers.plecs-agent.env]
PLECS_RPC_PORT = "1080"
PYTHONIOENCODING = "utf-8"
```

### 4.2 Cline / Cursor / Claude Desktop / Windsurf

```json
{
  "mcpServers": {
    "plecs-agent": {
      "command": "D:\\Python\\python.exe",
      "args": [
        "D:\\PLECS_AGENT\\agent\\mcp_launcher.py",
        "D:\\PLECS_AGENT\\server\\mcp_server.py"
      ],
      "cwd": "D:\\PLECS_AGENT",
      "env": { "PYTHONIOENCODING": "utf-8", "PLECS_RPC_PORT": "1080" }
    }
  }
}
```

各客户端的配置文件位置：

| 客户端 | 位置 |
|---|---|
| Codex CLI | `~/.codex/config.toml` |
| Cline（VS Code） | `%APPDATA%\Code\User\globalStorage\saoudrizwan.claude-dev\settings\cline_mcp_settings.json` |
| Cursor | `~/.cursor/mcp.json` |
| Claude Desktop | `%APPDATA%\Claude\claude_desktop_config.json` |

### 4.3 三个必须知道的坑

1. **必须经 `agent\mcp_launcher.py` 启动**，不能直接跑 `server\mcp_server.py`。
   mcp_server 里有 `print` 输出中文提示，直接跑会污染 stdio 的 JSON-RPC 帧，
   客户端报 `Failed to parse JSONRPC message from server`。
   `mcp_launcher.py` 把 `print` 改道到 stderr，协议流保持纯净。
2. **pip 安装后**配置里写 `command = "plecs-agent-mcp"`、`args = []` 即可
   （`--mode installed` 会生成这种写法）。
3. **PLECS 必须先启动并打开 XML-RPC Server**，否则只能用到「不连 PLECS」的
   工具（`plecs_theory_pi`、`plecs_inspect_schematic`、`plecs_lint_schematic` 等），
   其余工具会如实报「无法连接 PLECS」。

---

## 5. 环境变量

| 变量 | 缺省 | 作用 |
|---|---|---|
| `PLECS_RPC_PORT` | `1080` | PLECS XML-RPC 端口（改端口只改这里，不改代码） |
| `PLECS_INSTALL_DIR` | `D:\PLECS4.7.5;D:\PLECS4.8.2` | PLECS 安装根目录，多个用分号分隔。**队友机器上 PLECS 装在别处时必须设**：找元件库、模板库、工程目录都靠它 |
| `PLECS_COMPONENTS` | 无 | 只指定元件库文件 `components.plecs`（优先级高于 `PLECS_INSTALL_DIR`） |
| `PLECS_AGENT_RESULTS_DIR` | 仓库内 `results\`（pip 安装时 `~/.plecs-agent/results`） | 仿真产物与历史归档目录 |
| `PLECS_AGENT_ENV_FILE` | 无 | 显式指定 `.env` 路径 |
| `PLECS_AGENT_API_KEY` | 无 | LLM 的 key（也认 `DEEPSEEK_API_KEY` / `OPENAI_API_KEY`） |
| `PLECS_AGENT_BASE_URL` | `https://api.deepseek.com` | OpenAI 兼容端点 |
| `PLECS_AGENT_MODEL` | `deepseek-chat` | 模型名 |
| `PLECS_AGENT_MAX_ITERATIONS` | `8` | 单次任务最多几轮 LLM 决策 |
| `PLECS_AGENT_MAX_TOOL_CALLS` | `16` | 单次任务工具调用上限 |
| `PLECS_SIM_STORE` | `auto` | 波形落盘格式：`auto`=npz sidecar / `json`=整条内联（回滚用） |
| `PLECS_TEMPLATE_CACHE` | 开 | 设 `off` 关掉模板库指纹缓存 |

`.env` 查找顺序：`PLECS_AGENT_ENV_FILE` → 仓库根 `.env` → 当前工作目录 `.env`
→ `~/.plecs-agent/.env`（取第一个存在的）。

---

## 6. 命令行用法

```bat
:: 自然语言任务（需要 LLM key）
python -m agent "加载 BUCK 模型并仿真，分析输出电压与纹波"

:: 只看 MCP 工具清单与 schema（不需要 LLM key）
python -m agent --list-tools

:: 只验证 LLM 连通性
python -m agent --check-llm

:: 打印给队友的 MCP 配置
python -m agent.mcp_config --format toml
```

---

## 7. 目录结构

```
PLECS_AGENT/
├── agent/                    Agent 包（CLI + 能力模块）
│   ├── __main__.py           CLI 入口：python -m agent "..."
│   ├── mcp_launcher.py       MCP 启动器（stdout 净化 + 自动定位 server）
│   ├── mcp_config.py         打印 MCP 客户端配置（json / toml）
│   ├── config.py             环境变量与 .env 读取
│   ├── agent_loop.py         LLM ↔ 工具循环
│   ├── llm_client.py         OpenAI 兼容客户端
│   ├── mcp_client.py         MCP stdio 客户端
│   ├── plecs/                电路相关：解析 / 放置 / 布线 / 生成 / lint / 排版 / 网表
│   ├── tuning/               PI 整定：engine / metrics / bridge / records / params
│   └── optimizer/            理论初值 / 目标解析 / 经验记忆
├── server/
│   └── mcp_server.py         MCP Server：21 个工具的实现（单文件，约 6800 行）
├── test/                     回归脚本（v70~v83）与 pytest 用例
├── results/                  仿真产物（不入库）
├── .env.example              环境变量样例
├── pyproject.toml            打包元数据（pip 安装 / 构建 wheel 用）
├── requirements.txt          git clone 方式安装依赖
└── LICENSE                   MIT
```

同目录下 `D:\PLECS_AGENT\results\TEST\agent_test1.plecs` 是空白画布模板；
仓库里另有一份随包分发的 `agent/plecs/templates/blank_canvas.plecs`（内容相同），
pip 安装或刚 clone 时用它兜底。

---

## 8. 测试

```bat
:: 不需要 PLECS 的分层回归（L0 环境 → L1 旧路径 → L2 工具注册 → L3 只读 → L4 生成闸门）
python test\v81_migration_test.py --no-live

:: 只读工具 / 通道语义 / 布局规范
python test\v70_readonly_tools_test.py
python test\v73_channel_semantics_test.py
python test\v83_power_layout_test.py

:: pytest 风格的用例
pytest test -q
```

带 `--live` 的用例需要 PLECS 正在运行。

> 部分脚本（如 `v83_power_layout_test.py`、`v74_model_ops_test.py`）会读取
> `results\TEST\` 下的样例模型作夹具；`results\` 不入库，缺文件时这些脚本
> 会如实报「找不到样例」——属于环境缺夹具，不是代码问题。`v81 --no-live`
> 与 `pytest test -q` 不依赖这些夹具。

---

## 9. 安全约定

- **只写新文件**：`plecs_patch_model` / `plecs_build_circuit` / `plecs_connect` 等
  一律输出到新路径，源 `.plecs` 只读；写盘后会重新解析新文件逐项对账。
- **不改 PLECS 模型文件**：`set_component_parameters` 只改 PLECS 内存，
  XML-RPC 没有 save 方法，关窗口即丢——要落盘请用 `plecs_patch_model`。
- **密钥不入库**：`.env` 在 `.gitignore` 里；代码不保存也不打印密钥全文（只露尾 4 位）。
- **整定有静态安全闸门**：`plecs_tune_pi` 先做静态检查 + 分阶段试运行，参数越界直接拒绝。

---

## 10. 常见问题

| 现象 | 原因 / 处理 |
|---|---|
| 客户端报 `Failed to parse JSONRPC message from server` | 直接跑了 `server\mcp_server.py`。改用 `agent\mcp_launcher.py`（或 `plecs-agent-mcp`） |
| 工具都报「无法连接 PLECS」 | PLECS 没启动，或 XML-RPC Server 没开，或端口不对（设 `PLECS_RPC_PORT`） |
| 找不到元件库 / 模板 / 工程 | 设 `PLECS_INSTALL_DIR=E:\PLECS4.8.2`（多个用 `;` 分隔） |
| `plecs_tune_pi` 报 LLM 配置不可用 | 在仓库根放 `.env` 写 `PLECS_AGENT_API_KEY=...`，或先用 `safety_only=True` |
| 中文乱码 / `UnicodeEncodeError` | 客户端环境里设 `PYTHONIOENCODING=utf-8`（配置模板里已带） |
| `plecs_screenshot` 缺依赖 | `pip install pillow pywin32`（或 `pip install ".[gui]"`） |

---

## 11. 许可与贡献

MIT，见 [LICENSE](LICENSE)。欢迎提 issue / PR；提交前请先跑第 8 节的测试，
并确保改动没有把本机绝对路径写进代码（用环境变量，见第 5 节）。

---

## 12. 发布到 GitHub / Gitee（维护者用）

```bat
cd /d D:\PLECS_AGENT
git add -A
git commit -m "开源打包：pyproject / README / LICENSE / 环境变量化 / 清理中间产物"
git remote add origin https://github.com/<你的账号>/plecs-agent.git
git push -u origin main
```

发布前自查：

- `.env` 不在 `git ls-files` 里（含 API key，一旦推上去就必须换 key）；
- `results/`、`agent/logs/`、`codex/` 不在 `git ls-files` 里（体量大且含本机路径）；
- `python -m agent.mcp_config` 输出的配置里没有任何机器专属的硬编码路径；
- 想要分发离线包：`pip wheel . --no-deps -w dist` 生成的 `.whl` 可直接给队友
  `pip install plecs_agent-8.5.0-py3-none-any.whl`。

