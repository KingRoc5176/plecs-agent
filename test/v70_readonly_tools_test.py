"""V7.0 只读工具验证：plecs_inspect_schematic / plecs_screenshot / plecs_theory_pi

验证目标（全部不修改任何模型文件、不改变 PLECS 状态）：
    1. 三个工具能从 mcp_server 模块里取到且可调用；
    2. 输入校验分支能给出中文错误而不是抛异常；
    3. 正常输入能返回可读结果。

运行：
    cd D:\\PLECS_AGENT
    $env:PYTHONIOENCODING='utf-8'
    python test\\v70_readonly_tools_test.py

注意：本脚本只把 server 目录加入 sys.path 并 import 模块，
      不会执行 `mcp.run()`，因此不会抢占 stdio 的 MCP 通道。
"""

from __future__ import annotations

import math
import os
import sys

SERVER_DIR = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "server")

if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)

import mcp_server  # noqa: E402

PASSED = []
FAILED = []


def check(name: str, condition: bool, detail: str = "") -> None:
    """记录一条断言结果。"""

    if condition:
        PASSED.append(name)
        print("  [通过] %s" % name)

    else:
        FAILED.append(name)
        print("  [失败] %s %s" % (name, detail))


def section(title: str) -> None:
    print("\n" + "=" * 60)
    print(title)
    print("=" * 60)


# ---------------------------------------------------------------------------
# 0. 工具是否注册成功、是否可调用
# ---------------------------------------------------------------------------

section("0. 工具可用性")

for tool_name in ("plecs_inspect_schematic", "plecs_screenshot",
                  "plecs_theory_pi"):
    func = getattr(mcp_server, tool_name, None)
    check("%s 存在且可调用" % tool_name, callable(func),
          "实际类型：%r" % type(func))

# 已有的 7 个工具必须仍然存在（本节只是追加，不删除）
for tool_name in ("get_component", "set_component_parameters",
                  "simulate_model", "analyze_waveform",
                  "list_simulation_runs", "load_simulation_run",
                  "plot_waveform"):
    func = getattr(mcp_server, tool_name, None)
    check("既有工具 %s 未被破坏" % tool_name, callable(func))


# ---------------------------------------------------------------------------
# 1. plecs_inspect_schematic
# ---------------------------------------------------------------------------

section("1. plecs_inspect_schematic")

BUCK = r"D:\PLECS4.7.5\projects\BUCK.plecs"

if os.path.isfile(BUCK):
    text = mcp_server.plecs_inspect_schematic(BUCK)
    print(text[:1200])
    print("  ……（后面省略）")

    check("返回包含文件名", "BUCK.plecs" in text)
    check("返回包含元件清单", "元件（共" in text)
    check("返回包含电气连接段", "电气连接" in text)
    check("解析到 FETD2 元件", "FETD2" in text)
    check("返回长度合理（< 200KB）", len(text) < 200 * 1024,
          "实际 %d 字符" % len(text))

else:
    check("BUCK.plecs 存在", False, BUCK)

# ---- 输入校验分支 ----
section("1.1 输入校验")

empty = mcp_server.plecs_inspect_schematic("")
check("空路径被拒绝", empty.startswith("参数无效"), empty[:80])

wrong_ext = mcp_server.plecs_inspect_schematic(r"D:\PLECS4.7.5\projects\BUCK.txt")
check("非 .plecs 后缀被拒绝", "必须是 .plecs 文件" in wrong_ext, wrong_ext[:80])

missing = mcp_server.plecs_inspect_schematic(
    r"D:\PLECS4.7.5\projects\__nope__.plecs")
check("不存在的文件被拒绝", "文件不存在" in missing, missing[:80])


# ---------------------------------------------------------------------------
# 2. plecs_screenshot
# ---------------------------------------------------------------------------

section("2. plecs_screenshot")

shot = mcp_server.plecs_screenshot("v70_probe")
print(shot)

# 窗口被最小化时本工具应当如实报错，而不是崩溃
check("截图未抛出异常且返回文本", isinstance(shot, str) and len(shot) > 0)

if "截图已保存" in shot:
    path = shot.split("截图已保存：", 1)[1].split("（", 1)[0].strip()
    check("截图文件确实存在", os.path.isfile(path), path)
    check("截图位于 results/gui 下", "\\results\\gui\\" in path, path)

    from PIL import Image  # noqa: E402

    with Image.open(path) as image:
        check("截图尺寸非零", image.size[0] > 0 and image.size[1] > 0,
              str(image.size))
        print("  截图尺寸：%dx%d" % image.size)

else:
    check("报错信息包含可操作提示",
          "最小化" in shot or "没有可截图的 PLECS 窗口" in shot, shot[:120])
    print("  （PLECS 窗口当前不可截图，属预期分支，不算失败）")


# ---------------------------------------------------------------------------
# 3. plecs_theory_pi
# ---------------------------------------------------------------------------

section("3. plecs_theory_pi（boost 侧，V_drive = Vout）")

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
print(pi_text)

check("返回包含 kp_i", "kp_i" in pi_text)
check("返回包含推导段", "推导与检查" in pi_text)
check("plant=vout 时 V_drive 为 60", "V_drive = 60" in pi_text, pi_text[:200])

# ---- 与手算对照 ----
expect_kp_i = 2 * math.pi * 1000.0 * 220e-6 / 60.0
expect_ki_i = expect_kp_i * 0.05 / 220e-6
expect_kp_v = 2 * math.pi * 100.0 * 470e-6
expect_ki_v = expect_kp_v / (30.0 * 470e-6)

check("kp_i 与手算一致",
      ("%.6g" % expect_kp_i) in pi_text,
      "期望 %.6g，文本未包含" % expect_kp_i)
check("kp_v 与手算一致",
      ("%.6g" % expect_kp_v) in pi_text,
      "期望 %.6g，文本未包含" % expect_kp_v)
print("  手算参考：kp_i=%.6g ki_i=%.6g kp_v=%.6g ki_v=%.6g"
      % (expect_kp_i, expect_ki_i, expect_kp_v, expect_ki_v))

section("3.1 输入校验")

bad = mcp_server.plecs_theory_pi(
    inductance_h=float("nan"), capacitance_f=470e-6,
    load_resistance_ohm=30.0, series_resistance_ohm=0.05,
    v_in_v=21.55)
check("NaN 电感被拒绝", bad.startswith("参数无效"), bad[:80])

zero_r = mcp_server.plecs_theory_pi(
    inductance_h=220e-6, capacitance_f=470e-6,
    load_resistance_ohm=30.0, series_resistance_ohm=0.0,
    v_in_v=21.55)
check("r=0 被拒绝（Ki 会退化为 0）",
      "理论计算被拒绝" in zero_r, zero_r[:120])

wrong_plant = mcp_server.plecs_theory_pi(
    inductance_h=220e-6, capacitance_f=470e-6,
    load_resistance_ohm=30.0, series_resistance_ohm=0.05,
    v_in_v=21.55, plant="nonsense")
check("非法 plant 被拒绝",
      "理论计算被拒绝" in wrong_plant, wrong_plant[:120])

no_vout = mcp_server.plecs_theory_pi(
    inductance_h=220e-6, capacitance_f=470e-6,
    load_resistance_ohm=30.0, series_resistance_ohm=0.05,
    v_in_v=21.55, plant="vout")
check("plant=vout 缺 Vout 被拒绝",
      "理论计算被拒绝" in no_vout, no_vout[:120])


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------

section("汇总")
print("通过 %d 项，失败 %d 项" % (len(PASSED), len(FAILED)))

if FAILED:
    for name in FAILED:
        print("  ✗ %s" % name)

    raise SystemExit(1)

print("全部通过。")

