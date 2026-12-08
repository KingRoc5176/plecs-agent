"""V7.6 验证：瞬态指标（超调/上升/调节/稳态误差）暴露 + 整定结果落盘。

对应能力图的两处缺口：
    ④ 波形分析里的「超调」——算法本来就在整定引擎里，只是没暴露给通用工具；
    ⑤ 自主优化的最后一步——达标之后参数必须能落盘，否则关掉窗口就丢了。

安全设计（本脚本的核心约束）：
    * 全程不碰真实 PLECS：不调 simulate / set / load，也不切换到真实 proxy；
    * 落盘只写临时目录里 copy 出来的模型副本，源模型逐字节比对必须不变；
    * 不写 results/ 下任何文件（输出路径全部显式指向临时目录）。

验证目标：
    1. 工具仍 16 个；analyze_waveform 新增 reference / band_pct，
       plecs_tune_pi 新增 save_to_file / save_output_file，且都不是 required；
    2. transient_metrics 与整定引擎的 analyse() 对同一条波形给出**同一个**
       超调 / 上升时间 / 调节时间（这是「不写两套算法」的硬证据）；
       开关纹波被周期低通滤掉；reference=0、band_pct 越界等一律报错；
    3. analyze_waveform(reference=...) 只在给了参考值时追加【瞬态分析】块，
       不改变任何已有数值行；与 efficiency 同时给出时两块都在；
    4. _tuning_save_section 把最优 PI 写进新文件、源文件不变、
       元件找不到 / 两个环指向同一元件 / 输出同名 时一个字节都不写；
    5. _format_tuning_report 在有/无落盘时都如实说明参数究竟在哪。

运行：
    cd D:\\PLECS_AGENT
    $env:PYTHONIOENCODING='utf-8'
    & 'D:\\Python\\python.exe' test\\v76_transient_save_test.py
"""

from __future__ import annotations

import asyncio
import math
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER_DIR = os.path.join(ROOT_DIR, "server")

for _path in (SERVER_DIR, ROOT_DIR):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import mcp_server  # noqa: E402
from agent.plecs.component_placer import PlecsDocument  # noqa: E402
from agent.tuning import metrics as tuning_metrics  # noqa: E402

PASSED = []
FAILED = []
TMP_ROOT = tempfile.mkdtemp(prefix="v76_transient_save_")

MODEL_DCDC = "双向DCDC"
MODEL_DCDC_FILE = r"D:\PLECS4.7.5\projects\双向DCDC.plecs"

# 实测：双向DCDC.plecs 里两个 PID 都在**顶层**。
# 名字里的换行有两副面孔：.plecs 文件把它存成字面 \n 两个字符，
# 而 XML-RPC / 整定引擎给的是**真实换行**。落盘必须认这两种写法，
# 所以这里两种都造出来，用 chr() 拼装以避开源码转义歧义。
_NEWLINE = chr(10)
_LITERAL_N = chr(92) + "n"

PID_V = "Continuous PID" + _NEWLINE + "Controller"        # 真实换行（引擎写法）
PID_I = "Continuous PID" + _NEWLINE + "Controller1"
PID_V_FILE = "Continuous PID" + _LITERAL_N + "Controller"  # 文件里的字面 \n
PID_I_FILE = "Continuous PID" + _LITERAL_N + "Controller1"

_ORIGINAL_LATEST = mcp_server.latest_simulation


def check(name: str, condition: bool, detail: str = "") -> None:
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


def near(a, b, tol=1e-9) -> bool:
    try:
        return abs(float(a) - float(b)) <= tol

    except (TypeError, ValueError):
        return False


# ---------------------------------------------------------------------------
# 第 0 组：工具注册与参数可见性
# ---------------------------------------------------------------------------

section("第 0 组：工具注册与新增参数")

tools = {tool.name: tool for tool in asyncio.run(mcp_server.mcp.list_tools())}

check("工具总数不少于 16（V7.6 不加新工具，只加参数）",
      len(tools) >= 16, "实际 %d 个" % len(tools))

analyze_props = set(
    (tools["analyze_waveform"].inputSchema or {}).get("properties") or {})
check("analyze_waveform 暴露 reference", "reference" in analyze_props,
      repr(sorted(analyze_props)))
check("analyze_waveform 暴露 band_pct", "band_pct" in analyze_props)
check("analyze_waveform 原有参数没被顶掉",
      {"channel_index", "steady_window_s", "switching_frequency_hz",
       "channel", "efficiency"} <= analyze_props)
check("analyze_waveform 没有新增 required",
      not ((tools["analyze_waveform"].inputSchema or {}).get("required") or []),
      repr((tools["analyze_waveform"].inputSchema or {}).get("required")))

tune_props = set(
    (tools["plecs_tune_pi"].inputSchema or {}).get("properties") or {})
check("plecs_tune_pi 暴露 save_to_file", "save_to_file" in tune_props,
      repr(sorted(tune_props)))
check("plecs_tune_pi 暴露 save_output_file", "save_output_file" in tune_props)

tune_required = set(
    (tools["plecs_tune_pi"].inputSchema or {}).get("required") or [])
check("save_to_file / save_output_file 不是必填",
      not ({"save_to_file", "save_output_file"} & tune_required),
      repr(sorted(tune_required)))
check("plecs_tune_pi 必填仍是 4 项",
      tune_required == {"model_name", "model_file",
                        "ctrl_voltage", "ctrl_current"},
      repr(sorted(tune_required)))


# ---------------------------------------------------------------------------
# 第 1 组：transient_metrics 与整定引擎同口径
# ---------------------------------------------------------------------------

section("第 1 组：transient_metrics 与 analyse() 同口径")

FSW = 50e3
SAMPLE = 2e-5
COUNT = 1000
REF = 12.0

time_data = [index * SAMPLE for index in range(COUNT)]


def second_order_step(t: list, ref: float = REF,
                      wn: float = 2 * math.pi * 300,
                      zeta: float = 0.4) -> list:
    """标准二阶欠阻尼阶跃：理论超调 exp(-πζ/√(1-ζ²))。"""

    wd = wn * math.sqrt(1.0 - zeta * zeta)

    return [
        ref * (1.0 - math.exp(-zeta * wn * x)
               * (math.cos(wd * x)
                  + zeta / math.sqrt(1.0 - zeta * zeta) * math.sin(wd * x)))
        for x in t
    ]


clean = second_order_step(time_data)
rippled = [value + 0.2 * math.sin(2 * math.pi * FSW * x)
           for x, value in zip(time_data, clean)]

theory_overshoot = math.exp(-math.pi * 0.4 / math.sqrt(1 - 0.4 ** 2)) * 100.0

result = tuning_metrics.transient_metrics(time_data, rippled, REF,
                                          band_pct=2.0, fsw=FSW)

check("超调等于二阶理论值 exp(-πζ/√(1-ζ²))",
      near(result["overshoot_pct"], theory_overshoot, 0.01),
      "算得 %.6f%%，理论 %.6f%%" % (result["overshoot_pct"], theory_overshoot))
check("开关纹波（±0.2 V @50 kHz）被周期低通滤掉",
      near(result["overshoot_pct"],
           tuning_metrics.transient_metrics(time_data, clean, REF,
                                            fsw=FSW)["overshoot_pct"]))
check("尾段低通峰峰远小于判定带（不误判振荡）",
      result["oscillating"] is False,
      "pp%%=%.6f" % (result["lowpass_pp_tail_pct"] or -1))
check("稳态误差接近 0", abs(result["ss_error_pct"]) < 0.01,
      "%.6f%%" % result["ss_error_pct"])

# 与整定引擎逐项对账：同一波形、同一基准
engine_run = {"time": time_data, "values": [rippled], "channels": None}
engine_metrics = tuning_metrics.analyse(
    engine_run, tuning_metrics.Goals(v_ref=REF, band=0.02, fsw=FSW),
    {"i_ch": 0, "v_ch": 0})

check("超调与 analyse() 完全一致",
      near(result["overshoot_pct"], engine_metrics["V_overshoot_filt_pct"]),
      "%.9f vs %.9f" % (result["overshoot_pct"],
                        engine_metrics["V_overshoot_filt_pct"]))
check("上升时间与 analyse() 完全一致",
      near(result["rise_time_s"], engine_metrics["V_rise_time_s"]),
      "%r vs %r" % (result["rise_time_s"], engine_metrics["V_rise_time_s"]))
check("调节时间与 analyse() 完全一致",
      near(result["settle_s"], engine_metrics["V_band_settle_filt_s"]),
      "%r vs %r" % (result["settle_s"],
                    engine_metrics["V_band_settle_filt_s"]))
check("稳态误差与 analyse() 完全一致",
      near(result["ss_error"], engine_metrics["V_tail_error_v"]),
      "%r vs %r" % (result["ss_error"], engine_metrics["V_tail_error_v"]))

# 负向参考值：方向必须跟着参考值走，不能一律取 max
negative = tuning_metrics.transient_metrics(
    time_data, [-value for value in rippled], -REF, fsw=FSW)
check("负参考值时超调取反方向的极值",
      near(negative["overshoot_pct"], result["overshoot_pct"]),
      "%.9f vs %.9f" % (negative["overshoot_pct"], result["overshoot_pct"]))
check("负参考值时峰值是负向最小值", negative["peak"] < -REF,
      "peak=%r" % (negative["peak"],))

# 未进入稳态：振荡判据不得启用
short_t = [index * SAMPLE for index in range(60)]
short = tuning_metrics.transient_metrics(short_t,
                                        second_order_step(short_t),
                                        REF, fsw=FSW)
check("窗口内未稳态时不判振荡",
      short["oscillating"] is False and short["settled_in_window"] is False,
      "settled=%r osc=%r" % (short["settled_in_window"],
                             short["oscillating"]))
check("未稳态时会写明振荡判据不适用",
      any("振荡判据不适用" in note for note in short["notes"]),
      repr(short["notes"]))

# 参数校验：每一种非法输入都必须抛 ValueError 而不是给出数字
bad_inputs = [
    ("reference=0", lambda: tuning_metrics.transient_metrics(
        time_data, rippled, 0.0, fsw=FSW)),
    ("reference=inf", lambda: tuning_metrics.transient_metrics(
        time_data, rippled, float("inf"), fsw=FSW)),
    ("band_pct=0", lambda: tuning_metrics.transient_metrics(
        time_data, rippled, REF, band_pct=0.0, fsw=FSW)),
    ("band_pct=50", lambda: tuning_metrics.transient_metrics(
        time_data, rippled, REF, band_pct=50.0, fsw=FSW)),
    ("fsw=0", lambda: tuning_metrics.transient_metrics(
        time_data, rippled, REF, fsw=0.0)),
    ("长度不一致", lambda: tuning_metrics.transient_metrics(
        time_data, rippled[:-1], REF, fsw=FSW)),
    ("采样点不足", lambda: tuning_metrics.transient_metrics(
        [0.0], [1.0], REF, fsw=FSW)),
]

for label, call in bad_inputs:

    try:
        call()
        check("非法输入被拒绝：" + label, False, "没有抛异常")

    except ValueError:
        check("非法输入被拒绝：" + label, True)

    except Exception as exc:                                       # noqa: BLE001
        check("非法输入被拒绝：" + label, False,
              "抛了 %s 而不是 ValueError" % type(exc).__name__)


# ---------------------------------------------------------------------------
# 第 2 组：analyze_waveform(reference=...) 只追加、不改原有数值行
# ---------------------------------------------------------------------------

section("第 2 组：analyze_waveform 的瞬态块")

FAKE_CHANNELS = [
    {"index": 0, "port": 1, "component": "Out1", "source": "Vm2",
     "source_terminal": 3, "source_type": "Voltmeter",
     "quantity": "电压", "unit": "V", "label": "电压（Vm2）"},
    {"index": 1, "port": 2, "component": "Out2", "source": "Am1",
     "source_terminal": 3, "source_type": "Ammeter",
     "quantity": "电流", "unit": "A", "label": "电流（Am1）"},
    {"index": 2, "port": 3, "component": "Out3", "source": "Vm1",
     "source_terminal": 3, "source_type": "Voltmeter",
     "quantity": "电压", "unit": "V", "label": "电压（Vm1）"},
    {"index": 3, "port": 4, "component": "Out4", "source": "Am2",
     "source_terminal": 3, "source_type": "Ammeter",
     "quantity": "电流", "unit": "A", "label": "电流（Am2）"},
]


def fake_simulation() -> dict:
    """四通道假数据：Vout 为二阶阶跃，其余为直流。"""

    count = 1000
    step = [index * 2e-5 for index in range(count)]
    vout = second_order_step(step, ref=12.0, wn=2 * math.pi * 300, zeta=0.4)

    return {
        "model_name": MODEL_DCDC,
        "time": step,
        "values": [
            vout,
            [5.0] * count,
            [24.0] * count,
            [2.8] * count,
        ],
        "max_step_s": None,
        "stop_time_s": None,
        "source_run_id": "v76-fake-run",
        "source_kind": "simulate",
        "channels": FAKE_CHANNELS,
    }


def use_fake_simulation() -> None:
    mcp_server.latest_simulation = fake_simulation()


use_fake_simulation()
baseline = mcp_server.analyze_waveform(0, 0.002, 50000.0)

check("未给 reference 时报告里没有瞬态块",
      "瞬态分析" not in baseline, baseline[-120:])
check("原有稳态与纹波块仍在",
      "稳态分析" in baseline and "周期纹波" in baseline)

with_reference = mcp_server.analyze_waveform(0, 0.002, 50000.0,
                                             reference=12.0)
check("给 reference 后追加瞬态块", "瞬态分析" in with_reference)
check("瞬态块含超调与调节时间",
      "超调" in with_reference and "调节时间" in with_reference)
check("瞬态块保留通道语义",
      "电压" in with_reference and "Vm2" in with_reference)
check("原报告前缀逐字保留",
      with_reference.startswith(
          baseline.split("【效率（本次未计算）】")[0]),
      repr(with_reference[:80]))
check("超调数值与 metrics 一致",
      ("超调 %.4f%%" % result["overshoot_pct"]) in with_reference,
      repr([line for line in with_reference.splitlines()
            if "超调" in line]))

notion = mcp_server.analyze_waveform(0, 0.002, 50000.0,
                                     reference=12.0, band_pct=5.0)
check("band_pct 可调（5%）",
      "±5%" in notion, repr([line for line in notion.splitlines()
                             if "判定带" in line]))

both = mcp_server.analyze_waveform(
    0, 0.002, 50000.0, reference=12.0,
    efficiency="vin=Vm1,iin=Am2,vout=Vm2,iout=Am1")
check("瞬态块与效率块可共存",
      "瞬态分析" in both and "效率分析" in both)
check("瞬态块在效率块之前",
      both.index("瞬态分析") < both.index("效率分析"))

for label, kwargs in (
    ("reference=0", {"reference": 0}),
    ("reference=inf", {"reference": float("inf")}),
    ("reference=abc", {"reference": "abc"}),
    ("band_pct=60", {"reference": 12.0, "band_pct": 60}),
    ("band_pct=0", {"reference": 12.0, "band_pct": 0}),
):
    text = mcp_server.analyze_waveform(0, 0.002, 50000.0, **kwargs)
    check("非法瞬态参数被拒绝：" + label, "参数无效" in text, text[:80])


# ---------------------------------------------------------------------------
# 第 3 组：整定结果落盘（_tuning_save_section）
# ---------------------------------------------------------------------------

section("第 3 组：_tuning_save_section 落盘")

if not os.path.isfile(MODEL_DCDC_FILE):
    print("  跳过：找不到源模型 %s" % MODEL_DCDC_FILE)
    check("源模型存在（落盘测试前提）", False, MODEL_DCDC_FILE)

else:
    source_copy = os.path.join(TMP_ROOT, "dcdc_src.plecs")
    shutil.copyfile(MODEL_DCDC_FILE, source_copy)
    source_bytes = Path(source_copy).read_bytes()

    document = PlecsDocument.load(source_copy)

    check("源模型里两个 PID 都在顶层",
          PID_V_FILE in document.by_name and PID_I_FILE in document.by_name,
          repr([n for n in document.by_name
                if "pid" in n.lower() or "controller" in n.lower()]))

    summary = {
        "final_params": {
            "voltage": {"kp": 0.12, "ki": 8.4, "kd": 0.0},
            "current": {"kp": 0.03, "ki": 30.0, "kd": 0.0},
        },
        "verdict": "通过：全部控制目标满足",
    }

    tuned_file = os.path.join(TMP_ROOT, "dcdc_tuned.plecs")

    report = mcp_server._tuning_save_section(
        summary, MODEL_DCDC, source_copy,
        MODEL_DCDC + "/" + PID_V, MODEL_DCDC + "/" + PID_I, tuned_file)

    check("返回里报告了落盘结果", "落盘结果" in report, report[:200])
    check("确实写出了新文件", os.path.isfile(tuned_file), tuned_file)
    check("源文件逐字节未变",
          Path(source_copy).read_bytes() == source_bytes)
    check("报告里给出两个环的 kp/ki",
          ("kp=0.12" in report or "kp=0.120000" in report)
          and ("ki=8.4" in report or "ki=8.400000" in report),
          report[:400])

    if os.path.isfile(tuned_file):
        tuned = PlecsDocument.load(tuned_file)
        v_params = tuned.by_name[PID_V_FILE].parameters_dict()
        i_params = tuned.by_name[PID_I_FILE].parameters_dict()

        check("新文件里电压环 kp/ki 已落盘",
              near(v_params.get("kp"), 0.12) and near(v_params.get("ki"), 8.4),
              repr({k: v_params.get(k) for k in ("kp", "ki")}))
        check("新文件里电流环 kp/ki 已落盘",
              near(i_params.get("kp"), 0.03)
              and near(i_params.get("ki"), 30.0),
              repr({k: i_params.get(k) for k in ("kp", "ki")}))
        check("落盘没有动元件数量",
              len(tuned.by_name) == len(document.by_name),
              "%d vs %d" % (len(tuned.by_name), len(document.by_name)))
        check("真实换行写法被认成文件里的字面 \\n 元件",
              repr(PID_V_FILE) in report, report[:300])

    # ---- 失败路径：一个字节都不许写 ----
    ghost_file = os.path.join(TMP_ROOT, "ghost_out.plecs")

    ghost = mcp_server._tuning_save_section(
        summary, MODEL_DCDC, source_copy,
        MODEL_DCDC + "/NoSuchPID", MODEL_DCDC + "/" + PID_I, ghost_file)

    check("元件找不到时报告未执行",
          "未执行" in ghost and "未写任何文件" in ghost, ghost[:200])
    check("元件找不到时没有写文件", not os.path.isfile(ghost_file))
    check("元件找不到时列出候选 PID", "Controller" in ghost, ghost[:300])

    same = mcp_server._tuning_save_section(
        summary, MODEL_DCDC, source_copy,
        MODEL_DCDC + "/" + PID_V, MODEL_DCDC + "/" + PID_V,
        os.path.join(TMP_ROOT, "same_out.plecs"))

    check("两环指向同一元件时拒绝",
          "同一个元件" in same and "未写任何文件" in same, same[:200])

    sub = mcp_server._tuning_save_section(
        summary, MODEL_DCDC, source_copy,
        MODEL_DCDC + "/Sub/Continuous PID", MODEL_DCDC + "/" + PID_I,
        os.path.join(TMP_ROOT, "sub_out.plecs"))

    check("子系统内部元件会提示只支持顶层",
          "子系统" in sub or "未写任何文件" in sub, sub[:260])

    empty = mcp_server._tuning_save_section(
        {}, MODEL_DCDC, source_copy,
        MODEL_DCDC + "/" + PID_V, MODEL_DCDC + "/" + PID_I,
        os.path.join(TMP_ROOT, "empty_out.plecs"))

    check("没有 final_params 时不猜测",
          "未执行" in empty and "final_params" in empty, empty[:200])

    collide = mcp_server._tuning_save_section(
        summary, MODEL_DCDC, source_copy,
        MODEL_DCDC + "/" + PID_V, MODEL_DCDC + "/" + PID_I, source_copy)

    check("输出与源同名时被拒绝",
          "没有" in collide and "落盘" in collide, collide[:300])
    check("拒绝之后源文件仍然不变",
          Path(source_copy).read_bytes() == source_bytes)


# ---------------------------------------------------------------------------
# 第 4 组：整定报告如实说明参数在哪
# ---------------------------------------------------------------------------

section("第 4 组：_format_tuning_report 的落盘说明")

empty_summary = {"task_id": "t1", "model_name": MODEL_DCDC,
                 "model_file": "x.plecs", "verdict": "未完全达标"}

no_save_text = mcp_server._format_tuning_report(
    empty_summary, 1.0, "log.txt", "s.json", "s.md")

check("未落盘时写明 PI 只在内存里",
      "只存在于 PLECS 内存" in no_save_text, no_save_text[-200:])
check("未落盘时提示可以 save_to_file=True",
      "save_to_file=True" in no_save_text)

with_save_text = mcp_server._format_tuning_report(
    empty_summary, 1.0, "log.txt", "s.json", "s.md",
    save_section="【落盘结果】已写到 out.plecs")

check("落盘时附上落盘块",
      "【落盘结果】" in with_save_text, with_save_text[-200:])
check("落盘时不再说「只在内存里」",
      "只存在于 PLECS 内存" not in with_save_text)

mcp_server.latest_simulation = _ORIGINAL_LATEST


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------

print("\n" + "=" * 60)
print("通过 %d 项，失败 %d 项" % (len(PASSED), len(FAILED)))
print("=" * 60)

if FAILED:
    for name in FAILED:
        print("  [失败] %s" % name)

    sys.exit(1)

print("全部通过")
