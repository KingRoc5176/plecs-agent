"""V8.1 搬家回归：一条命令验证「位置 → 工具 → 图生 → lint → 仿真 → 分析」

为什么要这个文件
----------------
2026-11-18 把仓库从 ``D:\\PLECS4.7.5\\PLECS_AGENT`` 搬到 ``D:\\PLECS_AGENT``：
一次修掉 6 处写死路径、1 个既有布线缺陷（生成的 BUCK 出 R5 斜线），
验收靠 mcp 客户端加一堆临时脚本手工跑——这些步骤不落文件，下次再搬/再升级就没了。
本文件把它们固化成**可重复执行的分层回归**：

    L0 环境自洽   AGENT_ROOT / RESULTS_DIR 必须由本文件位置推导，不写死盘符
    L1 旧路径     代码与配置里不得再出现不带版本号的 D:\\PLECS\\...
    L2 工具注册   19 个工具全部在册（只增不减）
    L3 只读工具   inspect / lint / theory_pi / model_status 可用，
                  且 inspect 与 lint 数出来的元件数必须一致
    L4 图生闸门   build_topology 生成的 BUCK 必须 lint 全绿
                  （R5 斜线是本文件要守住的回归闸门）
    L5 实机链路   open → simulate(persist="none") → analyze；
                  参考模型与 results\\latest_simulation.json 前后必须逐位不变

运行
----
    cd D:\\PLECS_AGENT
    $env:PYTHONIOENCODING='utf-8'
    python test\\v81_migration_test.py             # 默认 auto：PLECS 在跑就跑 L5，否则跳过
    python test\\v81_migration_test.py --no-live   # 只跑 L0~L4，不需要 PLECS
    python test\\v81_migration_test.py --live      # L5 不可达算失败（验收/CI 用）

安全约定（本脚本的硬规矩）
--------------------------
1. 仿真一律 ``persist="none"``：**不写** ``results\\latest_simulation.json``、
   不写 ``results\\runs\\``。这条是被坑出来的——V8.1 验收时一次默认落盘就把
   v74 用例依赖的 6 通道 PFC 记录覆盖掉了；
2. 生成的电路写在临时目录，不污染 ``results\\TEST``；
3. L5 载入模型前先看窗口标题，带 ``*`` 就直接跳过，绝不替你丢掉未保存的修改；
   注意 PLECS 是单文档窗口，载入成功会替换掉当前那个**已保存**的模型；
4. 全程不调用 ``plecs.save`` / ``plecs.set``，源 .plecs 只读，前后核对 mtime+size。
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER_DIR = os.path.join(REPO_ROOT, "server")

if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)

import mcp_server  # noqa: E402

# ---------------------------------------------------------------------------
# 命令行开关
# ---------------------------------------------------------------------------

LIVE_MODE = "auto"          # auto / on / off

for _arg in sys.argv[1:]:

    if _arg == "--live":
        LIVE_MODE = "on"

    elif _arg == "--no-live":
        LIVE_MODE = "off"

    elif _arg in ("-h", "--help"):
        print(__doc__)
        raise SystemExit(0)

    else:
        print("未知参数：%s（可用：--live / --no-live）" % _arg)
        raise SystemExit(2)


PASSED = []
FAILED = []
SKIPPED = []


def check(name: str, condition: bool, detail: str = "") -> None:
    """记录一条断言结果。"""

    if condition:
        PASSED.append(name)
        print("  [通过] %s" % name)

    else:
        FAILED.append(name)
        print("  [失败] %s %s" % (name, detail))


def skip(name: str, reason: str) -> None:
    """记录一条跳过（不算失败，但要在汇总里看得见）。"""

    SKIPPED.append(name)
    print("  [跳过] %s（%s）" % (name, reason))


def section(title: str) -> None:
    print("\n" + "=" * 60)
    print(title)
    print("=" * 60)


# ---------------------------------------------------------------------------
# L0 环境自洽
# ---------------------------------------------------------------------------

section("L0 环境自洽（路径必须由本文件位置推导）")

print("  仓库根：%s" % mcp_server.AGENT_ROOT)
print("  结果目录：%s" % mcp_server.RESULTS_DIR)
print("  RPC：%s" % mcp_server.PLECS_RPC_URL)
print("  实机模式：%s" % LIVE_MODE)

check("AGENT_ROOT 与本文件所在仓库一致",
      os.path.normcase(os.path.abspath(mcp_server.AGENT_ROOT))
      == os.path.normcase(REPO_ROOT),
      "AGENT_ROOT=%s" % mcp_server.AGENT_ROOT)

check("AGENT_ROOT 的父目录名是 PLECS_AGENT（不是写死的盘符路径）",
      os.path.basename(mcp_server.AGENT_ROOT) == "PLECS_AGENT",
      os.path.basename(mcp_server.AGENT_ROOT))

check("RESULTS_DIR 落在仓库内",
      os.path.normcase(os.path.abspath(mcp_server.RESULTS_DIR)).startswith(
          os.path.normcase(REPO_ROOT) + os.sep),
      mcp_server.RESULTS_DIR)

check("latest_simulation.json 指向 RESULTS_DIR 下",
      os.path.normcase(os.path.abspath(mcp_server.LATEST_SIMULATION_JSON))
      == os.path.normcase(os.path.join(mcp_server.RESULTS_DIR,
                                       "latest_simulation.json")))

check("RPC 地址按 PLECS_RPC_PORT 拼装",
      mcp_server.PLECS_RPC_URL
      == "http://localhost:%d" % mcp_server.PLECS_RPC_PORT,
      mcp_server.PLECS_RPC_URL)


# ---------------------------------------------------------------------------
# L1 旧路径扫描
# ---------------------------------------------------------------------------

section("L1 旧路径扫描（代码与配置不得指向不带版本号的 D:\\PLECS）")

# 只匹配「D:\PLECS」后面不是字母数字/下划线/点/连字符的写法：
#   D:\PLECS\...        → 命中（旧安装目录，必须消灭）
#   D:\PLECS4.7.5\...   → 不命中（安装目录，允许存在）
#   D:\PLECS_AGENT\...  → 不命中（本仓库，允许存在）
OLD_PATH_PATTERN = re.compile(r"[Dd]:[\\/]PLECS(?![\w.\-])")

# 文档（.md）允许叙述历史，例如 README §0 写的「原名 D:\PLECS\PLECS_AGENT」。
SCAN_SUFFIXES = {".py", ".json", ".toml", ".bat", ".ps1", ".cmd",
                 ".yaml", ".yml", ".cfg", ".ini"}
SCAN_EXCLUDE_DIRS = {"results", "logs", "__pycache__", ".git", ".venv",
                     "backup", "node_modules"}

hits = []
scanned = 0

for walk_root, walk_dirs, walk_files in os.walk(REPO_ROOT):

    walk_dirs[:] = [name for name in walk_dirs
                    if name not in SCAN_EXCLUDE_DIRS]

    for file_name in walk_files:

        suffix = os.path.splitext(file_name)[1].lower()

        if file_name != ".env" and suffix not in SCAN_SUFFIXES:
            continue

        file_path = os.path.join(walk_root, file_name)

        # 本文件自己必须写出这个模式（正则、注释、断言参数），跳过自检。
        if os.path.normcase(file_path) == os.path.normcase(
                os.path.abspath(__file__)):
            continue

        scanned += 1

        try:
            with open(file_path, "r", encoding="utf-8",
                      errors="replace") as handle:
                for lineno, line in enumerate(handle, 1):
                    if OLD_PATH_PATTERN.search(line):
                        hits.append((file_path, lineno, line.strip()[:80]))

        except OSError as exc:                                     # noqa: BLE001
            print("  （读不了 %s：%s）" % (file_path, exc))

print("  扫描 %d 个代码/配置文件" % scanned)

check("没有指向旧安装目录的硬编码", not hits, "命中 %d 处" % len(hits))

for hit_path, hit_line, hit_text in hits[:10]:
    print("    %s:%d %s" % (os.path.relpath(hit_path, REPO_ROOT),
                            hit_line, hit_text))

check("旧的 D:\\PLECS 目录没有被重新创建",
      not os.path.isdir(r"D:\PLECS"),
      "该目录存在")



# ---------------------------------------------------------------------------
# L2 工具注册
# ---------------------------------------------------------------------------

section("L2 工具注册（只增不减）")

# V8.1 / PLECS Agent 1.30.0 的完整工具集，共 19 个。
EXPECTED_TOOLS = (
    "get_component",
    "set_component_parameters",
    "simulate_model",
    "analyze_waveform",
    "list_simulation_runs",
    "load_simulation_run",
    "plot_waveform",
    "plecs_inspect_schematic",
    "plecs_lint_schematic",
    "plecs_style_schematic",
    "plecs_screenshot",
    "plecs_theory_pi",
    "plecs_build_topology",
    "plecs_build_circuit",
    "plecs_connect",
    "plecs_open_model",
    "plecs_model_status",
    "plecs_patch_model",
    "plecs_tune_pi",
)

registered = {tool.name for tool in asyncio.run(mcp_server.mcp.list_tools())}

print("  实际注册 %d 个：%s" % (len(registered), ", ".join(sorted(registered))))

check("注册数量不少于 19", len(registered) >= len(EXPECTED_TOOLS),
      "实际 %d 个" % len(registered))

missing = [name for name in EXPECTED_TOOLS if name not in registered]
check("19 个工具全部在册", not missing, "缺少：%s" % ", ".join(missing))

extra = sorted(registered - set(EXPECTED_TOOLS))
if extra:
    print("  （新增工具，未纳入本表：%s）" % ", ".join(extra))


# ---------------------------------------------------------------------------
# L3 只读工具
# ---------------------------------------------------------------------------

section("L3 只读工具（inspect / lint / theory_pi / model_status）")


def _reference_model() -> str | None:
    """挑一个**有内容**的真实模型做只读检查。"""

    preferred = r"D:\PLECS4.7.5\projects\BUCK.plecs"

    if os.path.isfile(preferred):
        return preferred

    for root in mcp_server.MODEL_SEARCH_ROOTS:

        if not os.path.isdir(root):
            continue

        for name in sorted(os.listdir(root)):

            path = os.path.join(root, name)

            if not name.lower().endswith(".plecs"):
                continue

            try:
                if os.path.getsize(path) > 5 * 1024:
                    return path

            except OSError:
                continue

    return None


REFERENCE = _reference_model()
BLANK_CANVAS = os.path.join(mcp_server.RESULTS_DIR, "TEST", "agent_test1.plecs")

if REFERENCE is None:
    skip("L3 只读检查", "找不到可用的参考模型（MODEL_SEARCH_ROOTS 里没有 .plecs）")

else:
    print("  参考模型：%s" % REFERENCE)

    inspect_text = mcp_server.plecs_inspect_schematic(REFERENCE)

    check("inspect 返回元件清单", "元件（共" in inspect_text,
          inspect_text[:120])
    check("inspect 返回电气连接段", "电气连接" in inspect_text)

    count_match = re.search(r"元件（共 (\d+) 个", inspect_text)
    inspect_count = int(count_match.group(1)) if count_match else -1

    check("inspect 能解析出元件数", inspect_count > 0, str(inspect_count))

    lint_report = json.loads(mcp_server.plecs_lint_schematic(REFERENCE,
                                                             as_json=True))

    check("lint 返回合法 JSON",
          isinstance(lint_report, dict) and "counts" in lint_report)

    counts = lint_report.get("counts", {})
    print("  参考模型 lint：元件 %s / 连线 %s / error %s，warning %s，info %s"
          % (lint_report.get("component_count"),
             lint_report.get("connection_count"),
             counts.get("error"), counts.get("warning"), counts.get("info")))

    check("inspect 与 lint 数出的元件数一致",
          lint_report.get("component_count") == inspect_count,
          "inspect=%s lint=%s" % (inspect_count,
                                  lint_report.get("component_count")))

pi_text = mcp_server.plecs_theory_pi(
    inductance_h=220e-6,
    capacitance_f=470e-6,
    load_resistance_ohm=30.0,
    series_resistance_ohm=0.05,
    v_in_v=21.55,
    f_sw_hz=20000.0,
    fc_i_hz=1000.0,
    fc_v_hz=100.0,
    plant="vout",
    v_out_v=60.0,
)

expect_kp_i = 2 * math.pi * 1000.0 * 220e-6 / 60.0
expect_kp_v = 2 * math.pi * 100.0 * 470e-6

check("theory_pi 的 kp_i 与手算一致",
      ("%.6g" % expect_kp_i) in pi_text, "期望 %.6g" % expect_kp_i)
check("theory_pi 的 kp_v 与手算一致",
      ("%.6g" % expect_kp_v) in pi_text, "期望 %.6g" % expect_kp_v)

status_text = mcp_server.plecs_model_status()

check("model_status 返回文本",
      isinstance(status_text, str) and len(status_text) > 0,
      repr(status_text)[:120])
print("  model_status 首行：%s"
      % (status_text.splitlines()[0] if status_text else ""))



# ---------------------------------------------------------------------------
# L4 图生 + lint 闸门
# ---------------------------------------------------------------------------

section("L4 图生 + lint 闸门（R5 斜线回归）")


def _stamp(path: str):
    """(mtime_ns, size)：前后比对，证明「只读」不是嘴上说的。"""

    try:
        info = os.stat(path)

    except OSError:
        return None

    return (info.st_mtime_ns, info.st_size)


TEMPLATE = BLANK_CANVAS if os.path.isfile(BLANK_CANVAS) else REFERENCE
GATE_DIR = tempfile.mkdtemp(prefix="v81_gate_")
GATE_FILE = os.path.join(GATE_DIR, "v81_gate_buck.plecs")

template_before = None

if TEMPLATE is None:
    skip("L4 图生闸门", "既没有空白画布也没有参考模型可供当模板")

else:
    print("  画布模板：%s" % TEMPLATE)
    print("  输出文件：%s" % GATE_FILE)

    template_before = _stamp(TEMPLATE)

    build_text = mcp_server.plecs_build_topology(
        template_model=TEMPLATE,
        output_file=GATE_FILE,
        vin_v=24.0,
        inductance_h=300e-6,
        capacitance_f=1000e-6,
        load_resistance_ohm=30.0,
        fsw_hz=20000.0,
        duty=0.5,
        add_ground=True,
        add_measurement=True,
        blank_canvas=True,
    )

    check("build_topology 自证全部通过", "自证全部通过" in build_text,
          build_text[:200])
    check("输出文件确实生成", os.path.isfile(GATE_FILE), GATE_FILE)
    check("模板模型未被改动", _stamp(TEMPLATE) == template_before)

    if os.path.isfile(GATE_FILE):

        gate_text = mcp_server.plecs_lint_schematic(GATE_FILE, as_json=True)
        gate = json.loads(gate_text)
        gate_counts = gate.get("counts", {})
        gate_codes = [item.get("code") for item in gate.get("findings", [])]

        print("  生成电路 lint：元件 %s / 连线 %s / error %s，warning %s，info %s"
              % (gate.get("component_count"), gate.get("connection_count"),
                 gate_counts.get("error"), gate_counts.get("warning"),
                 gate_counts.get("info")))

        # ↓↓↓ 这两条就是本次修复的回归闸门 ↓↓↓
        # 修复前：BUCK_S1:2 → BUCK_D1:2 被拼成 (460,300)→(300,700) 的斜线，
        #         报「R5 折线出现斜线段」共 1 条 error。
        check("生成电路没有 error（R5 不许回来）",
              gate_counts.get("error") == 0,
              "error=%s，codes=%s" % (gate_counts.get("error"),
                                      ",".join(str(c) for c in gate_codes)))
        check("生成电路没有 R5 斜线段",
              "R5" not in gate_codes,
              ",".join(str(c) for c in gate_codes))

        check("生成电路没有 warning", gate_counts.get("warning") == 0,
              "warning=%s" % gate_counts.get("warning"))
        check("lint 判定 ok", gate.get("ok") is True)
        check("元件数合理（>= 8）", (gate.get("component_count") or 0) >= 8,
              str(gate.get("component_count")))
        check("连线数合理（>= 5）", (gate.get("connection_count") or 0) >= 5,
              str(gate.get("connection_count")))

        check("生成电路能被 inspect 回读",
              "元件（共" in mcp_server.plecs_inspect_schematic(GATE_FILE))



# ---------------------------------------------------------------------------
# L5 实机链路
# ---------------------------------------------------------------------------

section("L5 实机链路（open → simulate → analyze，原件必须不变）")


def _rpc_state() -> tuple[bool, str]:
    """RPC 通不通；不通也要给出原因，不要只说 False。"""

    try:
        mcp_server.proxy.plecs.statistics()
        return True, ""

    except Exception as exc:                                       # noqa: BLE001
        return False, "%s: %s" % (type(exc).__name__, exc)


def _window_title() -> tuple[str, str]:
    """(标题, 读不到时的原因)。"""

    try:
        gui = mcp_server._import_agent_module("agent.plecs.gui_session")
        return (gui.get_window_info().title or ""), ""

    except Exception as exc:                                       # noqa: BLE001
        return "", "%s: %s" % (type(exc).__name__, exc)


def _run_live() -> None:
    """真正跑 L5；每一项都自带断言。"""

    title, title_error = _window_title()

    if "*" in title:
        skip("L5 实机链路",
             "PLECS 当前模型有未保存修改（标题 %r），不替你关掉" % title)
        return

    if not title:
        print("  （读不到窗口标题：%s；载入后 PLECS 会替换当前模型）"
              % title_error)

    latest_before = _stamp(mcp_server.LATEST_SIMULATION_JSON)
    reference_before = _stamp(REFERENCE) if REFERENCE else None

    open_text = mcp_server.plecs_open_model(GATE_FILE, confirm_open=True)
    model_name = os.path.splitext(os.path.basename(GATE_FILE))[0]

    check("载入成功（plecs.load 返回 0）", "返回 0" in open_text,
          open_text[:300])
    check("载入后能回读根参数", "TimeSpan" in open_text, open_text[:300])

    # 关键：persist="none" —— 不碰 results\latest_simulation.json 与 runs\。
    sim_text = mcp_server.simulate_model(
        model_name=model_name,
        stop_time_s=0.05,
        persist="none",
    )

    check("仿真完成", "仿真状态：完成" in sim_text, sim_text[:300])

    samples_match = re.search(r"采样点数：(\d+)", sim_text)
    sample_count = int(samples_match.group(1)) if samples_match else -1
    check("采样点数 >= 200", sample_count >= 200, str(sample_count))

    channel_match = re.search(r"输出通道数：(\d+)", sim_text)
    channel_count = int(channel_match.group(1)) if channel_match else -1
    check("至少 1 个输出通道", channel_count >= 1, str(channel_count))

    analyze_text = mcp_server.analyze_waveform(
        channel_index=0,
        steady_window_s=0.005,
        switching_frequency_hz=20000.0,
    )

    check("分析报告含稳态段", "【稳态分析】" in analyze_text,
          analyze_text[:200])

    mean_match = re.search(r"平均值（采样点算术平均）：(-?\d+\.\d+)",
                           analyze_text)
    vout = float(mean_match.group(1)) if mean_match else float("nan")
    expected = 24.0 * 0.5

    check("稳态电压落在 Buck 增益附近（%.1f V 的 ±40%%）" % expected,
          math.isfinite(vout) and 0.6 * expected <= vout <= 1.4 * expected,
          "实测 %.4f V" % vout)
    print("  稳态 Vout ≈ %.4f V（Vin=24 V，duty=0.5，开环欠阻尼）" % vout)

    check("results/latest_simulation.json 未被改动（persist=none 生效）",
          _stamp(mcp_server.LATEST_SIMULATION_JSON) == latest_before,
          "latest 记录被覆盖了")

    if REFERENCE:
        check("参考模型未被改动", _stamp(REFERENCE) == reference_before,
              REFERENCE)

    check("画布模板未被改动", _stamp(TEMPLATE) == template_before, TEMPLATE)


rpc_ok, rpc_reason = _rpc_state()

if LIVE_MODE == "off":
    skip("L5 实机链路", "已指定 --no-live")

elif not rpc_ok:
    if LIVE_MODE == "on":
        check("PLECS XML-RPC 可达", False, rpc_reason or "未知原因")

    else:
        skip("L5 实机链路",
             "PLECS 未运行或 XML-RPC Server 未开启：%s" % rpc_reason)

else:
    print("  PLECS XML-RPC 可达：%s" % mcp_server.PLECS_RPC_URL)

    if TEMPLATE is None or not os.path.isfile(GATE_FILE):
        skip("L5 实机链路", "L4 没有生成可载入的电路")

    else:
        _run_live()


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------

section("汇总")

print("通过 %d 项，失败 %d 项，跳过 %d 项"
      % (len(PASSED), len(FAILED), len(SKIPPED)))

if TEMPLATE is not None:
    print("临时产物目录：%s" % GATE_DIR)

if SKIPPED:
    for name in SKIPPED:
        print("  - 跳过：%s" % name)

if FAILED:
    for name in FAILED:
        print("  ✗ %s" % name)

    raise SystemExit(1)

print("全部通过。")

