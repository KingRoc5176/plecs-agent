"""V7.5 验证：通用电路搭建（plecs_build_circuit）+ 效率指标（analyze_waveform）。

安全设计（本脚本的核心约束）：
    * 全程不碰真实 PLECS：proxy 换成对任何 RPC 都断言失败的假对象，
      这两项新能力都不允许触发 load / set / simulate；
    * 所有输出都写到临时目录，模板模型（BUCK.plecs）只读，并逐字节比对未变；
    * 不写 results/ 下任何文件（输出路径全部显式指向临时目录）。

验证目标：
    1. G1：plecs_build_circuit 已注册（工具总数 16），且不顶掉旧工具；
    2. G1：plan_circuit 的静态校验——未知类型 / 端子无证据 / 参数名不存在 /
       元件重名 / 端子被重复引用 / 连线引用不存在的元件 / 坐标只给一半——
       一律报错，且**不产生任何文件**；
    3. G1：build_circuit 端到端——元件与连线真的落盘、自证全通过、
       模板模型字节未变、网络式写法生成 Branch、只有元件也能写、
       blank_canvas 只留新电路且保留仿真设置、已存在输出拒绝覆盖；
    4. G4：analyze_waveform 的效率——角色式 / 位置式 / 功率通道三种写法都算出
       96%，通道名写错时列出候选，未给 efficiency 时只列候选不替用户挑，
       并且原有数值行一个字都不改。

运行：
    cd D:\\PLECS_AGENT
    $env:PYTHONIOENCODING='utf-8'
    & 'D:\\Python\\python.exe' test\\v75_circuit_ops_test.py
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER_DIR = os.path.join(ROOT_DIR, "server")

for _path in (SERVER_DIR, ROOT_DIR):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import mcp_server  # noqa: E402
from agent.plecs import circuit_builder  # noqa: E402
from agent.plecs.component_placer import PlecsDocument  # noqa: E402
from agent.plecs.component_wirer import same_net  # noqa: E402

PASSED = []
FAILED = []
TMP_ROOT = tempfile.mkdtemp(prefix="v75_circuit_")

# 元件/端子证据齐全的真实模型（Resistor 1/2、Capacitor 1/2、Ground 1 …）
MODEL_TEMPLATE_FILE = r"D:\PLECS4.7.5\projects\BUCK.plecs"
BLANK_CANVAS_FILE = os.path.join(ROOT_DIR, "results", "TEST", "agent_test1.plecs")

_ORIGINAL_PROXY = mcp_server.proxy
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


class FakePlecs:
    """任何 RPC 都断言失败：搭建电路与效率计算都不需要 PLECS。"""

    def __getattr__(self, name):
        raise AssertionError("测试里不应该调用 plecs.%s" % name)


class FakeProxy:
    def __init__(self):
        self.plecs = FakePlecs()


def expect_error(label: str, callback, keyword: str = "") -> str:
    """断言 callback 抛 CircuitError 且说明里含 keyword，返回说明文本。"""

    try:
        callback()

    except circuit_builder.CircuitError as exc:
        text = str(exc)
        check(label, keyword in text, text[:160])
        return text

    except Exception as exc:                                   # noqa: BLE001
        check(label, False, "抛了 %s 而不是 CircuitError：%s"
              % (type(exc).__name__, exc))
        return ""

    check(label, False, "竟然成功了（这里应该是错误路径）")
    return ""


# ---------------------------------------------------------------------------
# 第 0 组：工具注册
# ---------------------------------------------------------------------------

section("第 0 组：工具注册")

registered = {tool.name for tool in asyncio.run(mcp_server.mcp.list_tools())}

check("工具总数不少于 16（V7.5 基线；后续版本只增不减）",
      len(registered) >= 16, "实际 %d 个" % len(registered))
check("plecs_build_circuit 已注册", "plecs_build_circuit" in registered,
      repr(sorted(registered)))
check("旧工具没被顶掉",
      {"get_component", "set_component_parameters", "simulate_model",
       "analyze_waveform", "plecs_build_topology",
       "plecs_tune_pi"} <= registered, repr(sorted(registered)))


# ---------------------------------------------------------------------------
# 第 1 组：plan_circuit 的静态校验（不写任何文件）
# ---------------------------------------------------------------------------

section("第 1 组：plan_circuit 静态校验")

before_files = set(os.listdir(TMP_ROOT))

expect_error("未知元件类型 → 拒绝",
             lambda: circuit_builder.plan_circuit(
                 MODEL_TEMPLATE_FILE,
                 [{"type": "NotARealComponent", "name": "X1"}]),
             "模板")

expect_error("端子号没有证据 → 拒绝",
             lambda: circuit_builder.plan_circuit(
                 MODEL_TEMPLATE_FILE,
                 [{"type": "Resistor", "name": "X1"}],
                 [{"a": "X1", "pa": 1, "b": "X1", "pb": 9}]),
             "没有端子")

expect_error("参数名不存在 → 拒绝",
             lambda: circuit_builder.plan_circuit(
                 MODEL_TEMPLATE_FILE,
                 [{"type": "Resistor", "name": "X1",
                   "parameters": {"RR": "1"}}]),
             "没有参数")

expect_error("同一端子被引用两次 → 拒绝",
             lambda: circuit_builder.plan_circuit(
                 MODEL_TEMPLATE_FILE,
                 [{"type": "Resistor", "name": "X1"},
                  {"type": "Capacitor", "name": "X2"}],
                 [{"a": "X1", "pa": 1, "b": "X2", "pb": 1},
                  {"a": "X1", "pa": 1, "b": "X2", "pb": 2}]),
             "只能属于一条")

expect_error("元件名与模板模型重名 → 拒绝",
             lambda: circuit_builder.plan_circuit(
                 MODEL_TEMPLATE_FILE,
                 [{"type": "Resistor", "name": "R1"}]),
             "已存在")

expect_error("连线引用不存在的元件 → 拒绝",
             lambda: circuit_builder.plan_circuit(
                 MODEL_TEMPLATE_FILE,
                 [{"type": "Resistor", "name": "X1"}],
                 [{"a": "X1", "pa": 1, "b": "NO_SUCH", "pb": 1}]),
             "不存在")

expect_error("坐标只给一半 → 拒绝",
             lambda: circuit_builder.plan_circuit(
                 MODEL_TEMPLATE_FILE,
                 [{"type": "Resistor", "name": "X1", "x": 10}]),
             "坐标")

expect_error("rotation 非 0/90/180/270 → 拒绝",
             lambda: circuit_builder.plan_circuit(
                 MODEL_TEMPLATE_FILE,
                 [{"type": "Resistor", "name": "X1", "rotation": 45}]),
             "rotation")

expect_error("parts 为空 → 拒绝",
             lambda: circuit_builder.plan_circuit(MODEL_TEMPLATE_FILE, []),
             "至少要给一个元件")

check("校验失败时一个文件都没产生",
      set(os.listdir(TMP_ROOT)) == before_files,
      repr(sorted(set(os.listdir(TMP_ROOT)) - before_files)))


# ---------------------------------------------------------------------------
# 第 2 组：build_circuit 端到端（真实写文件，模板只读）
# ---------------------------------------------------------------------------

section("第 2 组：build_circuit 端到端")

source_bytes = Path(MODEL_TEMPLATE_FILE).read_bytes()
source_components = len(PlecsDocument.load(MODEL_TEMPLATE_FILE).components)

out_basic = os.path.join(TMP_ROOT, "basic.plecs")
build = circuit_builder.build_circuit(
    MODEL_TEMPLATE_FILE, out_basic,
    [{"type": "Resistor", "name": "V75_R1", "parameters": {"R": "15"}},
     {"type": "Capacitor", "name": "V75_C1", "parameters": {"C": "1e-6"}}],
    [{"a": "V75_R1", "pa": 1, "b": "V75_C1", "pb": 1}])

check("自证全部通过", build.ok(), build.describe_checks())
check("输出文件存在", os.path.isfile(out_basic), out_basic)
check("模板模型字节未变",
      Path(MODEL_TEMPLATE_FILE).read_bytes() == source_bytes)
check("模板模型里的原元件没被删",
      len(PlecsDocument.load(out_basic).components) == source_components + 2)

document = PlecsDocument.load(out_basic)

check("新增元件按名可查",
      "V75_R1" in document.by_name and "V75_C1" in document.by_name)
check("参数值写对了",
      dict(document.by_name["V75_R1"].parameters).get("R") == "15")
check("连线端子真的同网", same_net(out_basic, "V75_R1", 1, "V75_C1", 1))
check("自动布局给了坐标",
      document.by_name["V75_R1"].position != document.by_name["V75_C1"].position)

# 网络式写法：一个网络 3 个端子 → 1 条 Connection + 1 个 Branch
out_net = os.path.join(TMP_ROOT, "net.plecs")
build_net = circuit_builder.build_circuit(
    MODEL_TEMPLATE_FILE, out_net,
    [{"type": "Resistor", "name": "N1"},
     {"type": "Resistor", "name": "N2"},
     {"type": "Capacitor", "name": "N3"}],
    [{"net": "NODE", "terminals": [["N1", 1], ["N2", 1], ["N3", 1]]}])

check("网络式写法自证通过", build_net.ok(), build_net.describe_checks())
check("网络式只写 1 条 Connection", len(build_net.wires) == 1,
      str(len(build_net.wires)))
check("三个端子真的同网",
      same_net(out_net, "N1", 1, "N2", 1) and same_net(out_net, "N1", 1, "N3", 1))
check("文件里真的出现 Branch 块",
      "Branch {" in Path(out_net).read_text(encoding="utf-8-sig"))

# 只有元件、不接任何端子
out_parts = os.path.join(TMP_ROOT, "parts_only.plecs")
build_parts = circuit_builder.build_circuit(
    MODEL_TEMPLATE_FILE, out_parts,
    ["Resistor:P1:100:200", "Capacitor:P2:400:200"])

check("只有元件也能写（连线 0 条）",
      build_parts.ok() and not build_parts.wires,
      build_parts.describe_checks())
check("字符串写法被解析成坐标",
      PlecsDocument.load(out_parts).by_name["P1"].position == (100, 200))

# blank_canvas：只留新电路，但保留仿真设置
out_blank = os.path.join(TMP_ROOT, "blank.plecs")
build_blank = circuit_builder.build_circuit(
    MODEL_TEMPLATE_FILE, out_blank,
    [{"type": "Resistor", "name": "B1", "x": 100, "y": 100}],
    blank_canvas=True)

document_blank = PlecsDocument.load(out_blank)
model_settings = [line for line in PlecsDocument.load(MODEL_TEMPLATE_FILE).lines
                  if line.strip().startswith(("StartTime", "TimeSpan",
                                              "Solver", "MaxStep"))]

check("blank_canvas 只留新电路",
      build_blank.ok() and len(document_blank.components) == 1
      and not document_blank.connections,
      build_blank.describe_checks())
check("blank_canvas 保留仿真设置",
      bool(model_settings)
      and all(line in document_blank.lines for line in model_settings),
      repr(model_settings[:3]))

# 输出文件已存在：默认拒绝，且不碰已有内容
existing = os.path.join(TMP_ROOT, "existing.plecs")
Path(existing).write_text("dummy-content", encoding="utf-8")

expect_error("输出已存在 → 拒绝覆盖",
             lambda: circuit_builder.build_circuit(
                 MODEL_TEMPLATE_FILE, existing,
                 ["Resistor:E1:100:200"]),
             "已存在")

check("拒绝时已有文件内容没变",
      Path(existing).read_text(encoding="utf-8") == "dummy-content")

build_over = circuit_builder.build_circuit(
    MODEL_TEMPLATE_FILE, existing, ["Resistor:E1:100:200"], overwrite=True)

check("overwrite=True 才真的覆盖", build_over.ok(), build_over.describe_checks())

# 空白画布模板（0 元件 0 连线）也能用
if os.path.isfile(BLANK_CANVAS_FILE):
    out_from_blank = os.path.join(TMP_ROOT, "from_blank_canvas.plecs")
    build_from_blank = circuit_builder.build_circuit(
        BLANK_CANVAS_FILE, out_from_blank,
        [{"type": "Resistor", "name": "K1", "x": 100, "y": 100},
         {"type": "Resistor", "name": "K2", "x": 400, "y": 100}],
        [{"a": "K1", "pa": 1, "b": "K2", "pb": 1}])

    check("空白画布模板也能搭电路", build_from_blank.ok(),
          build_from_blank.describe_checks())

else:
    print("  [跳过] 空白画布模板不存在：%s" % BLANK_CANVAS_FILE)


# ---------------------------------------------------------------------------
# 第 3 组：MCP 工具 plecs_build_circuit（报告与错误路径）
# ---------------------------------------------------------------------------

section("第 3 组：MCP 工具 plecs_build_circuit")

mcp_server.proxy = FakeProxy()

tool_out = os.path.join(TMP_ROOT, "tool.plecs")
tool_text = mcp_server.plecs_build_circuit(
    template_model=MODEL_TEMPLATE_FILE,
    parts=[{"type": "Resistor", "name": "MT1", "parameters": {"R": "5"}},
           {"type": "Capacitor", "name": "MT2"}],
    links=["MT1:1-MT2:1"],
    output_file=tool_out)

check("工具返回自证通过", "自证全部通过" in tool_text, tool_text[:200])
check("工具报告输出路径", tool_out in tool_text)
check("工具输出文件真的存在", os.path.isfile(tool_out))
check("工具给出了下一步指引", "下一步" in tool_text)

bad_out = os.path.join(TMP_ROOT, "tool_bad.plecs")
bad_text = mcp_server.plecs_build_circuit(
    template_model=MODEL_TEMPLATE_FILE,
    parts=[{"type": "Resistor", "name": "MT3"}],
    links=[{"a": "MT3", "pa": 1, "b": "MT3", "pb": 9}],
    output_file=bad_out)

check("工具在端子无证据时报错并给出可用端子",
      "没有端子" in bad_text and "[1, 2]" in bad_text, bad_text[:200])
check("工具报错时没有留下半成品", not os.path.isfile(bad_out))

empty_text = mcp_server.plecs_build_circuit(
    template_model=MODEL_TEMPLATE_FILE, parts=[], output_file=bad_out)

check("parts 为空被拒绝", "至少要给一个元件" in empty_text, empty_text[:160])

same_text = mcp_server.plecs_build_circuit(
    template_model=MODEL_TEMPLATE_FILE,
    parts=[{"type": "Resistor", "name": "MT4"}],
    output_file=MODEL_TEMPLATE_FILE)

check("拒绝覆盖模板模型本身", "不能是 template_model" in same_text,
      same_text[:160])


# ---------------------------------------------------------------------------
# 第 4 组：analyze_waveform 效率指标（图④）
# ---------------------------------------------------------------------------

section("第 4 组：analyze_waveform 效率")


def channels_4way(power: bool = False) -> list:
    """4 通道语义：ch0=Vm1，ch1=Am1，ch2=Vm2，ch3=Am2。"""

    first = ("功率", "W") if power else ("电压", "V")
    second = ("功率", "W") if power else ("电流", "A")
    source_type = "Wattmeter" if power else "Voltmeter"
    current_type = "Wattmeter" if power else "Ammeter"

    return [
        {"index": 0, "port": 1, "component": "Out1", "source": "Vm1",
         "source_type": source_type,
         "quantity": first[0], "unit": first[1]},
        {"index": 1, "port": 2, "component": "Out2", "source": "Am1",
         "source_type": current_type,
         "quantity": second[0], "unit": second[1]},
        {"index": 2, "port": 3, "component": "Out3", "source": "Vm2",
         "source_type": source_type,
         "quantity": first[0], "unit": first[1]},
        {"index": 3, "port": 4, "component": "Out4", "source": "Am2",
         "source_type": current_type,
         "quantity": second[0], "unit": second[1]},
    ]


def simulation_4way(values=None, power: bool = False) -> dict:
    """Vin=24V / Iin=5A / Vout=12V / Iout=9.6A → 效率 96%。"""

    time_data = [index * 1e-4 for index in range(100)]
    values = values or [[24.0] * 100, [5.0] * 100, [12.0] * 100, [9.6] * 100]

    return {
        "model_name": "v75_eff",
        "time": time_data,
        "values": values,
        "channels": channels_4way(power=power),
        "source_run_id": "v75-fake-run",
        "source_kind": "simulate",
    }


mcp_server.latest_simulation = simulation_4way()
base_report = mcp_server.analyze_waveform()

check("未给 efficiency 时不计算、只列候选",
      "【效率（本次未计算）】" in base_report
      and "效率 η" not in base_report, base_report[-260:])
check("候选里点明了电压/电流通道数",
      "2 个电压通道、2 个电流通道" in base_report)


def stable_block(text: str) -> list:
    """取【稳态分析】块的原始行，用来比对数值行格式有没有被改动。"""

    collected = []
    keep = False

    for line in text.splitlines():

        if line.startswith("【"):
            keep = line.startswith("【稳态分析】")

        if keep:
            collected.append(line)

    return collected


role_report = mcp_server.analyze_waveform(
    efficiency="vin=Vm1,iin=Am1,vout=Vm2,iout=Am2")

check("角色式写法算出 96%",
      "效率 η（Pout/Pin×100）：96.0000 %" in role_report, role_report[-300:])
check("Pin / Pout / 损耗都在",
      "输入功率 Pin：120.000000" in role_report
      and "输出功率 Pout：115.200000" in role_report
      and "损耗 Ploss（Pin-Pout）：4.800000" in role_report)
check("效率通道点明了用了哪一路",
      "输入电压（通道 1，电压, V；来源 Vm1）" in role_report
      and "输出电流（通道 4，电流, A；来源 Am2）" in role_report)
check("原有数值行一个字都没改",
      stable_block(base_report) == stable_block(role_report),
      repr(stable_block(role_report)[:2]))

positional_report = mcp_server.analyze_waveform(efficiency="0,1,2,3")
check("位置式写法（索引）同样算出 96%",
      "96.0000 %" in positional_report, positional_report[-200:])

named_positional = mcp_server.analyze_waveform(efficiency="Vm1,Am1,Vm2,Am2")
check("位置式写法（通道名）同样算出 96%",
      "96.0000 %" in named_positional, named_positional[-200:])

mcp_server.latest_simulation = simulation_4way(
    values=[[120.0] * 100, [120.0] * 100, [115.2] * 100, [115.2] * 100],
    power=True)
power_report = mcp_server.analyze_waveform(efficiency="pin=Vm1,pout=Vm2")

check("功率通道写法算出 96%",
      "96.0000 %" in power_report, power_report[-300:])

mcp_server.latest_simulation = simulation_4way()

missing_report = mcp_server.analyze_waveform(
    efficiency="vin=NO_SUCH,iin=Am1,vout=Vm2,iout=Am2")

check("通道名写错时列出候选而不是猜一个",
      "无法确定" in missing_report and "通道 1（电压" in missing_report,
      missing_report[:200])

role_typo = mcp_server.analyze_waveform(efficiency="vx=Vm1,iin=Am1")
check("角色拼错时列出可用角色",
      "不认识" in role_typo and "vin" in role_typo, role_typo[:200])

short_spec = mcp_server.analyze_waveform(efficiency="0,1")
check("段数不够时明确报错", "4 段" in short_spec, short_spec[:200])

index_out = mcp_server.analyze_waveform(efficiency="0,1,2,9")
check("索引超出范围时报错", "超出范围" in index_out, index_out[:200])

mcp_server.latest_simulation = {
    "model_name": "v75_single",
    "time": [index * 1e-4 for index in range(100)],
    "values": [[12.0] * 100],
    "channels": [{"index": 0, "port": 1, "component": "Out1",
                  "source": "Vm1", "quantity": "电压", "unit": "V"}],
}
single_report = mcp_server.analyze_waveform()

check("单通道模型不会冒出效率提示", "效率" not in single_report,
      single_report[-160:])


# ---------------------------------------------------------------------------
# 收尾
# ---------------------------------------------------------------------------

mcp_server.proxy = _ORIGINAL_PROXY
mcp_server.latest_simulation = _ORIGINAL_LATEST

print("\n" + "=" * 60)
print("汇总")
print("=" * 60)
print("共 %d 项：通过 %d 项，失败 %d 项"
      % (len(PASSED) + len(FAILED), len(PASSED), len(FAILED)))
print("临时目录：%s" % TMP_ROOT)

if FAILED:
    print("\n失败项：")

    for item in FAILED:
        print("  - %s" % item)

sys.exit(1 if FAILED else 0)
