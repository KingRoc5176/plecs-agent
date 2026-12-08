"""V7.3 通道语义验证：analyze_waveform / plot_waveform 带上信号名与单位

安全设计（本脚本的核心约束）：
    全程只读，绝不触碰真实 PLECS：
    * .plecs 只按只读方式解析（agent.plecs.component_placer 的只读视图）；
    * 假 proxy 拦截所有 XML-RPC 调用，不会真的 simulate / load / set；
    * persist_simulation 打桩，不写 results/ 下任何文件；
    * 绘图目录与波形文件名改到临时目录，不污染 results/waveforms。

验证目标：
    1. 证据链：根级 Output 端子 → Output 元件 Index → 上游 Ammeter/Voltmeter
       → 物理量与单位，每一跳都能在 .plecs 里复核；
    2. 无 Output 元件 / 文件缺失 / 上游类型未知 三种情况一律降级成
       「未识别」或「未命名」，绝不用元件名暗示物理量；
    3. 语义随仿真数据一起持久化，历史记录重新加载后仍然保留；
    4. 长度不匹配的语义被丢弃，而不是错位贴到别的通道上；
    5. analyze_waveform / plot_waveform 的输出带上通道语义，
       但数值行格式保持不变 —— agent/tuning/engine.py 依赖它解析浮点数。

运行：
    cd D:\\PLECS_AGENT
    $env:PYTHONIOENCODING='utf-8'
    & 'D:\\Python\\python.exe' test\\v73_channel_semantics_test.py
"""

from __future__ import annotations

import os
import sys
import tempfile

SERVER_DIR = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "server")

if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)

import mcp_server  # noqa: E402

PASSED = []
FAILED = []
TMP_ROOT = tempfile.mkdtemp(prefix="v73_channel_")

# 有顶层 Output 端口的真实模型：Out1(Index=1) ← Am1.3（Ammeter）
MODEL_WITH_OUTPUT = "双向DCDC"
MODEL_WITH_OUTPUT_FILE = r"D:\PLECS4.7.5\projects\双向DCDC.plecs"

# 只有 Scope、没有顶层 Output 的真实模型
MODEL_WITHOUT_OUTPUT = "BUCK"
MODEL_WITHOUT_OUTPUT_FILE = r"D:\PLECS4.7.5\projects\BUCK.plecs"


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


def fake_simulation(channel_count: int = 1, sample_count: int = 500) -> dict:
    """构造一份假的仿真数据：不经过 PLECS，只满足 analyze/plot 的输入要求。"""

    time_data = [index * 1e-5 for index in range(sample_count)]
    values = [
        [1.0 + 0.001 * index + 0.01 * channel
         for index in range(sample_count)]
        for channel in range(channel_count)
    ]

    return {
        "model_name": MODEL_WITH_OUTPUT,
        "time": time_data,
        "values": values,
        "max_step_s": None,
        "stop_time_s": None,
        "source_run_id": "v73-fake-run",
        "source_kind": "simulate",
    }


_ORIGINAL_LATEST = mcp_server.latest_simulation
_ORIGINAL_PROXY = mcp_server.proxy
_ORIGINAL_PERSIST = mcp_server.persist_simulation
_ORIGINAL_WAVEFORMS_DIR = mcp_server.WAVEFORMS_DIR


# ---------------------------------------------------------------------------
# 0. 工具注册没被破坏
# ---------------------------------------------------------------------------

section("0. 工具注册回归")

import asyncio  # noqa: E402

registered = {tool.name for tool in asyncio.run(mcp_server.mcp.list_tools())}

check("注册数量不少于 16（V7.4 基线；后续版本只增不减）",
      len(registered) >= 16, "实际 %d 个" % len(registered))
check("analyze_waveform 仍在", "analyze_waveform" in registered)
check("plot_waveform 仍在", "plot_waveform" in registered)


# ---------------------------------------------------------------------------
# 1. 证据链：Output 元件 ← Index ← 上游 Ammeter → 电流 / A
# ---------------------------------------------------------------------------

section("1. 证据链（双向DCDC：Out1 ← Am1.3，Ammeter）")

described = mcp_server.describe_output_channels(MODEL_WITH_OUTPUT)

check("解析成功", described["ok"], str(described["notes"]))
check("定位到模型文件", described["model_file"] == MODEL_WITH_OUTPUT_FILE,
      str(described["model_file"]))
check("通道数为 1", len(described["channels"]) == 1,
      str(len(described["channels"])))

channel = described["channels"][0] if described["channels"] else {}

check("通道索引 0-based 从 0 开始", channel.get("index") == 0, str(channel))
check("端口号为 1", channel.get("port") == 1, str(channel))
check("承载端口的 Output 元件是 Out1", channel.get("component") == "Out1",
      str(channel))
check("上游信号源是 Am1", channel.get("source") == "Am1", str(channel))
check("上游端子是 3", channel.get("source_terminal") == 3, str(channel))
check("上游类型是 Ammeter", channel.get("source_type") == "Ammeter",
      str(channel))
check("物理量为电流", channel.get("quantity") == "电流", str(channel))
check("单位为 A", channel.get("unit") == "A", str(channel))
check("标签写明物理量与来源", channel.get("label") == "电流（Am1）",
      str(channel.get("label")))

# 文件级交叉验证：根级 Output 端子声明个数必须与通道数一致
document = mcp_server._import_agent_module(
    "agent.plecs.component_placer").PlecsDocument.load(MODEL_WITH_OUTPUT_FILE)

check("根级 Output 端子声明 1 个",
      mcp_server._count_root_output_terminals(document) == 1,
      str(mcp_server._count_root_output_terminals(document)))


# ---------------------------------------------------------------------------
# 2. 三种降级路径：都不许猜名字
# ---------------------------------------------------------------------------

section("2. 降级路径（无 Output / 文件缺失）")

without = mcp_server.describe_output_channels(MODEL_WITHOUT_OUTPUT)

check("无 Output 的模型解析为 ok=False", without["ok"] is False)
check("无 Output 时不产出通道", without["channels"] == [], str(without["channels"]))
check("原因写明没有顶层输出端口",
      any("没有任何 Output 元件" in note for note in without["notes"]),
      str(without["notes"]))

check("无 Output 时根级端子计数为 0",
      mcp_server._count_root_output_terminals(
          mcp_server._import_agent_module(
              "agent.plecs.component_placer").PlecsDocument.load(
                  MODEL_WITHOUT_OUTPUT_FILE)) == 0)

missing = mcp_server.describe_output_channels("V73_不存在的模型")

check("文件缺失时 ok=False", missing["ok"] is False)
check("文件缺失时不产出通道", missing["channels"] == [])
check("原因写明定位失败",
      any("未能定位" in note or "未能在已知目录里定位" in note
          for note in missing["notes"]),
      str(missing["notes"]))

check("模型名带路径分隔符时拒绝猜测",
      mcp_server._resolve_model_file("..\\evil") is None)
check("空模型名返回 None", mcp_server._resolve_model_file("") is None)


# ---------------------------------------------------------------------------
# 3. 渲染三档：有单位 / 未识别 / 未命名
# ---------------------------------------------------------------------------

section("3. 渲染三档")

ready = [channel]
check("有物理量时渲染成「电流, A；来源 Am1」",
      mcp_server.describe_channel_text(ready, 0) == "电流, A；来源 Am1",
      mcp_server.describe_channel_text(ready, 0))
check("标题写法为「通道 1（...）」",
      mcp_server.format_channel_heading(ready, 0)
      == "通道 1（电流, A；来源 Am1）",
      mcp_server.format_channel_heading(ready, 0))

unknown_quantity = [{
    "component": "Out9", "source": "Sum9",
    "source_type": "Sum", "quantity": "未识别", "unit": None,
}]
check("上游类型未知时标注未识别而不是猜单位",
      mcp_server.describe_channel_text(unknown_quantity, 0)
      == "未识别；Output 元件 Out9，上游 Sum9",
      mcp_server.describe_channel_text(unknown_quantity, 0))

check("完全没有语义时写「未命名」",
      mcp_server.describe_channel_text(None, 0) == "未命名")
check("通道索引越界时写「未命名」",
      mcp_server.describe_channel_text(ready, 5) == "未命名")
check("语义项不是字典时写「未命名」",
      mcp_server.describe_channel_text([None], 0) == "未命名")


# ---------------------------------------------------------------------------
# 4. payload 往返：写盘带上语义，读回能还原，错位则丢弃
# ---------------------------------------------------------------------------

section("4. payload 往返与错位保护")

with_meta = fake_simulation(channel_count=1)
with_meta["channels"] = [channel]
with_meta["model_file"] = MODEL_WITH_OUTPUT_FILE

payload = mcp_server._build_payload(with_meta, run_id="v73-run")

check("payload 带上了 channels", payload["channels"] == [channel],
      str(payload.get("channels")))
check("payload 带上了 model_file",
      payload["model_file"] == MODEL_WITH_OUTPUT_FILE,
      str(payload.get("model_file")))

text = mcp_server._serialize_payload(payload)

check("payload 可序列化且能还原",
      mcp_server._validate_run_payload(
          __import__("json").loads(text), "v73-run")["channels"] == [channel])

# 语义项数与通道数不一致时必须丢弃，不能错位贴到别的通道上
mismatched = fake_simulation(channel_count=2)
mismatched["channels"] = [channel]

payload = mcp_server._build_payload(mismatched, run_id="v73-run2")
check("通道数与语义数不一致时不写入", payload["channels"] is None,
      str(payload.get("channels")))

bad_payload = mcp_server._build_payload(with_meta, run_id="v73-run3")
bad_payload["channels"] = [channel, channel]

restored = mcp_server._validate_run_payload(bad_payload, "v73-run3")
check("文件里语义数与通道数不符时忽略", restored["channels"] is None,
      str(restored.get("channels")))
check("忽略时给出说明", bool(restored.get("channel_meta_note")),
      str(restored.get("channel_meta_note")))

legacy = mcp_server._build_payload(with_meta, run_id="v73-run4")
legacy.pop("channels")
legacy.pop("model_file")

restored = mcp_server._validate_run_payload(legacy, "v73-run4")
check("旧记录没有语义字段也能加载", restored["channels"] is None)
check("旧记录不产生多余告警", restored.get("channel_meta_note") is None,
      str(restored.get("channel_meta_note")))


# ---------------------------------------------------------------------------
# 5. attach_channel_semantics：只算一次，不匹配就放弃
# ---------------------------------------------------------------------------

section("5. attach_channel_semantics")

already = fake_simulation(channel_count=1)
already["channels"] = [channel]

described_again = mcp_server.attach_channel_semantics(already)

check("已有语义时直接复用", described_again["channels"] == [channel])
check("已有语义时不再产生说明", described_again["notes"] == [],
      str(described_again["notes"]))

fresh = fake_simulation(channel_count=1)
described_fresh = mcp_server.attach_channel_semantics(fresh)

check("首次调用补上语义", fresh.get("channels") == [channel],
      str(fresh.get("channels")))
check("首次调用返回 ok", described_fresh["ok"] is True,
      str(described_fresh))
check("同时记下 model_file",
      fresh.get("model_file") == MODEL_WITH_OUTPUT_FILE,
      str(fresh.get("model_file")))

wrong_count = fake_simulation(channel_count=3)
described_wrong = mcp_server.attach_channel_semantics(wrong_count)

check("通道数不匹配时不写入语义", wrong_count.get("channels") is None,
      str(wrong_count.get("channels")))
check("通道数不匹配时说明原因",
      any("不一致" in note for note in described_wrong["notes"]),
      str(described_wrong["notes"]))

empty = fake_simulation(channel_count=1)
empty["model_name"] = MODEL_WITHOUT_OUTPUT
described_empty = mcp_server.attach_channel_semantics(empty)

check("模型无 Output 时保持无语义", empty.get("channels") is None)
check("无 Output 时说明落在内存数据里",
      bool(empty.get("channel_meta_note")), str(empty.get("channel_meta_note")))


# ---------------------------------------------------------------------------
# 6. analyze_waveform：头部带语义，数值行格式不变
# ---------------------------------------------------------------------------

section("6. analyze_waveform 报告")

labeled = fake_simulation(channel_count=1)
labeled["channels"] = [channel]

mcp_server.latest_simulation = labeled
report = mcp_server.analyze_waveform()

check("分析通道带物理量与来源",
      "分析通道：1（电流, A；来源 Am1）" in report,
      report.splitlines()[1] if len(report.splitlines()) > 1 else report)
check("报告写明单位", "单位：A（下列数值均为此单位）" in report)
check("不再输出「单位：未知」", "单位：未知" not in report)
check("数值行格式保持不变（整定引擎依赖）",
      "平均值（采样点算术平均）：" in report
      and "时间加权 RMS（梯形积分）：" in report)

plain = fake_simulation(channel_count=1)

mcp_server.latest_simulation = plain
report = mcp_server.analyze_waveform()

check("无语义时通道标注未命名", "分析通道：1（未命名）" in report,
      report.splitlines()[1] if len(report.splitlines()) > 1 else report)
check("无语义时单位写未知", "单位：未知" in report)

unknown_model = fake_simulation(channel_count=1)
unknown_model["model_name"] = MODEL_WITHOUT_OUTPUT

mcp_server.latest_simulation = unknown_model
report = mcp_server.analyze_waveform()

check("模型无 Output 时仍然标注未命名", "分析通道：1（未命名）" in report)


# ---------------------------------------------------------------------------
# 7. plot_waveform：标题与返回文本带语义，图写到临时目录
# ---------------------------------------------------------------------------

section("7. plot_waveform 输出")

WAVEFORMS_TMP = os.path.join(TMP_ROOT, "waveforms")
mcp_server.WAVEFORMS_DIR = WAVEFORMS_TMP

mcp_server.latest_simulation = labeled

result = mcp_server.plot_waveform(channel_index=0)
plot_text = "".join(
    item.text for item in result if getattr(item, "text", None))

check("返回文本带通道语义", "通道：1（电流, A；来源 Am1）" in plot_text,
      plot_text.splitlines()[2] if len(plot_text.splitlines()) > 2 else plot_text)
check("绘图未报错", "绘图失败" not in plot_text, plot_text)
check("PNG 已写入临时目录",
      os.path.isdir(WAVEFORMS_TMP) and bool(os.listdir(WAVEFORMS_TMP)),
      str(WAVEFORMS_TMP))

before = len(os.listdir(WAVEFORMS_TMP)) if os.path.isdir(WAVEFORMS_TMP) else 0

result = mcp_server.plot_waveform(channel_index=0, title="自定义标题")
custom_text = "".join(
    item.text for item in result if getattr(item, "text", None))

check("自定义标题不影响语义说明", "通道：1（电流, A；来源 Am1）" in custom_text)
check("自定义标题时仍能出图",
      os.path.isdir(WAVEFORMS_TMP)
      and len(os.listdir(WAVEFORMS_TMP)) == before + 1)

mcp_server.latest_simulation = plain

result = mcp_server.plot_waveform(channel_index=0)
plain_text = "".join(
    item.text for item in result if getattr(item, "text", None))

check("无语义时绘图仍可用", "绘图失败" not in plain_text, plain_text)
check("无语义时返回文本标注未命名", "通道：1（未命名）" in plain_text, plain_text)


# ---------------------------------------------------------------------------
# 8. simulate_model：仿真结束就有语义，且不写真实 results/
# ---------------------------------------------------------------------------

section("8. simulate_model 报告")


class _FakePlecs:
    """只实现本测试需要的两个 RPC，任何其他调用都不存在。"""

    @staticmethod
    def simulate(model_name, options=None):
        return {
            "Time": [0.0, 5e-4, 1e-3],
            "Values": [[1.0, 2.0, 3.0]],
        }

    @staticmethod
    def get(path):
        return "0"


class _FakeProxy:
    plecs = _FakePlecs()


def _fake_persist(simulation, mode="full"):
    """假落盘。V8.0 起 `persist_simulation` 多了 `mode`（full/summary/none），
    simulate_model 内部用 `mode=...` 关键字调用，假实现必须同步签名 ——
    否则会 TypeError，被 simulate_model 记成「仿真失败」，连带 3 项断言假失败。
    """
    return {
        "run_id": "v73-fake-run",
        "mode": mode,
        "latest_path": os.path.join(TMP_ROOT, "latest_simulation.json"),
        "archive_path": os.path.join(TMP_ROOT, "runs", "v73-fake-run.json"),
        "latest_error": None,
        "archive_error": None,
    }


mcp_server.proxy = _FakeProxy()
mcp_server.persist_simulation = _fake_persist

sim_report = mcp_server.simulate_model(MODEL_WITH_OUTPUT)

check("仿真报告写完成", "仿真状态：完成" in sim_report, sim_report)
check("通道行带物理量与来源",
      "通道 1（电流, A；来源 Am1）：" in sim_report, sim_report)
check("通道行仍保留最小值/最大值",
      "最小值=" in sim_report and "最大值=" in sim_report, sim_report)
check("仿真后内存数据带上语义",
      mcp_server.latest_simulation.get("channels") == [channel],
      str(mcp_server.latest_simulation.get("channels")))

# 内存数据里带语义后，analyze 不需要再解析文件也能标注
sim_analysis = mcp_server.analyze_waveform()
check("仿真后立即分析能标注语义",
      "分析通道：1（电流, A；来源 Am1）" in sim_analysis, sim_analysis)

no_output_report = mcp_server.simulate_model(MODEL_WITHOUT_OUTPUT)

check("无 Output 的模型仍能回报仿真结果",
      "仿真状态：完成" in no_output_report, no_output_report)
check("无 Output 时通道写成未命名",
      "通道 1（未命名）：" in no_output_report, no_output_report)
check("无 Output 时给出语义说明",
      "通道语义说明" in no_output_report, no_output_report)


# ---------------------------------------------------------------------------
# 9. 历史记录列表也展示通道语义
# ---------------------------------------------------------------------------

section("9. list_simulation_runs 展示语义")

_ORIGINAL_RUNS_DIR = mcp_server.RUNS_DIR
RUNS_TMP = os.path.join(TMP_ROOT, "runs")
os.makedirs(RUNS_TMP, exist_ok=True)

run_payload = mcp_server._build_payload(with_meta, run_id="v73-history")
run_payload["saved_at"] = "2026-11-06T20:00:00"

with open(os.path.join(RUNS_TMP, "v73-history.json"), "w",
          encoding="utf-8") as handle:
    handle.write(mcp_server._serialize_payload(run_payload))

legacy_payload = mcp_server._build_payload(with_meta, run_id="v73-legacy")
legacy_payload["saved_at"] = "2026-11-06T19:00:00"
legacy_payload.pop("channels")

with open(os.path.join(RUNS_TMP, "v73-legacy.json"), "w",
          encoding="utf-8") as handle:
    handle.write(mcp_server._serialize_payload(legacy_payload))

mcp_server.RUNS_DIR = RUNS_TMP
listing = mcp_server.list_simulation_runs()

check("列出 2 条记录", "共 2 条" in listing, listing.splitlines()[0]
      if listing.splitlines() else listing)
check("列表带通道语义行",
      "通道语义    : 通道 1（电流, A；来源 Am1）" in listing, listing)
check("旧记录不带语义行", listing.count("通道语义") == 1,
      str(listing.count("通道语义")))

metadata = mcp_server._read_run_metadata(
    os.path.join(RUNS_TMP, "v73-history.json"))

check("元数据带 channels", metadata.get("channels") == [channel],
      str(metadata.get("channels")))
check("元数据仍丢弃 time / values",
      "time" not in metadata and "values" not in metadata, str(list(metadata)))

mcp_server.RUNS_DIR = _ORIGINAL_RUNS_DIR


# ---------------------------------------------------------------------------
# 收尾：恢复被改动的模块状态
# ---------------------------------------------------------------------------

mcp_server.latest_simulation = _ORIGINAL_LATEST
mcp_server.proxy = _ORIGINAL_PROXY
mcp_server.persist_simulation = _ORIGINAL_PERSIST
mcp_server.WAVEFORMS_DIR = _ORIGINAL_WAVEFORMS_DIR

section("汇总")

total = len(PASSED) + len(FAILED)
print("共 %d 项：通过 %d 项，失败 %d 项" % (total, len(PASSED), len(FAILED)))
print("临时目录：%s" % TMP_ROOT)

if FAILED:
    print("\n失败项：")
    for name in FAILED:
        print("  - %s" % name)
    sys.exit(1)

print("全部通过")




