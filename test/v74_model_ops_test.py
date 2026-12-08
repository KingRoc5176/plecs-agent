"""V7.4 验证：模型状态（statistics）、参数落盘（patch）、按名选通道、整定通道语义。

安全设计（本脚本的核心约束）：
    * 全程不碰真实 PLECS：proxy 一律换成假对象，statistics 不会真的发出去；
      假对象对未实现的 RPC 直接抛断言错误，防止测试顺手触发 load/set/simulate；
    * 参数落盘只写临时目录里 copy 出来的副本，源模型只读，并逐字节比对未被改动；
    * 不写 results/ 下任何文件（输出路径全部显式指向临时目录）。

验证目标：
    1. G2：plecs_model_status 用 plecs.statistics() 列出模型；RPC 不可用时
       降级成磁盘扫描并写明原因，绝不把“文件存在”说成“模型已载入”；
    2. G2：_resolve_model_file 先扫目录、查不到再问 statistics，PLECS 没开时行为不变；
    3. G5：plecs_patch_model 只改目标 Value 行，源文件字节不变，
       元件名/参数名不存在、输出同名、未授权覆盖等情况一律整体不写；
    4. G6：analyze_waveform 支持按信号名选通道，歧义/未命中时报错并列出候选，
       int 路径的数值行格式与行为完全不变；
    5. G6：metrics.resolve_channels 从通道语义推导 i/v/lv 通道，
       语义缺失/长度不符/歧义时退回 V3.3 硬编码并写明原因；
       engine 用该映射算指标，并在结论里如实写出通道来源。

运行：
    cd D:\\PLECS_AGENT
    $env:PYTHONIOENCODING='utf-8'
    & 'D:\\Python\\python.exe' test\\v74_model_ops_test.py
"""

from __future__ import annotations

import asyncio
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
from agent.tuning import engine as tuning_engine  # noqa: E402
from agent.tuning import metrics as tuning_metrics  # noqa: E402

PASSED = []
FAILED = []
TMP_ROOT = tempfile.mkdtemp(prefix="v74_model_ops_")

MODEL_DCDC = "双向DCDC"
MODEL_DCDC_FILE = r"D:\PLECS4.7.5\projects\双向DCDC.plecs"
MODEL_BUCK_FILE = r"D:\PLECS4.7.5\projects\BUCK.plecs"

# 「旧记录缺通道语义」那两组用的模型：必须**磁盘上真实存在**、且有 1 个顶层
# Output（`BUCK_Vm1`，电压 V）。
# 原来用的是 `buck_20261106_180938.plecs`（某次历史仿真的 run 模型），该文件
# 已随 results 清理而消失，补算只能报「未能在已知目录里定位 …，通道只能显示
# 编号」，两项断言因此假失败（2026-11-12 实测）。换成同族的常驻样例模型，
# 断言口径（命中通道 1 / 电压, V / 写回 1 条 channels）保持不变。
LEGACY_MODEL = "buck_perf_check"
LEGACY_MODEL_FILE = os.path.join(ROOT_DIR, "results", "TEST",
                                 "buck_perf_check.plecs")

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
    """只实现 statistics()；其余 RPC 一律断言失败，确保不会误触发真实动作。"""

    def __init__(self, statistics_result):
        self._result = statistics_result
        self.calls = []

    def statistics(self):
        self.calls.append("statistics")

        if isinstance(self._result, BaseException):
            raise self._result

        return self._result

    def __getattr__(self, name):
        raise AssertionError("测试里不应该调用 plecs.%s" % name)


class FakeProxy:
    def __init__(self, statistics_result):
        self.plecs = FakePlecs(statistics_result)


def use_fake_proxy(statistics_result) -> FakeProxy:
    proxy = FakeProxy(statistics_result)
    mcp_server.proxy = proxy

    return proxy


def sample_statistics(ghost_name: str = "ghost_model_v74") -> dict:
    """构造一份与实测结构一致的 statistics 返回（含一个路径不存在的模型）。"""

    return {
        "models": [
            {"id": MODEL_DCDC, "filename": MODEL_DCDC_FILE,
             "state": "idle", "library": False, "age": 1.5},
            {"id": "PLECS_Library_Sample",
             "filename": os.path.join(TMP_ROOT, "library_sample.plecs"),
             "state": "idle", "library": True, "age": 0.2},
            {"id": ghost_name,
             "filename": os.path.join(TMP_ROOT, "ghost.plecs"),
             "state": "idle", "library": False, "age": 0.0},
        ]
    }


def fake_channels() -> list:
    """三通道语义：ch0=电流(Am1)，ch1=电压(Vm2)，ch2=电压(Vm1)。"""

    return [
        {"index": 0, "port": 1, "component": "Out1", "source": "Am1",
         "source_terminal": 3, "source_type": "Ammeter",
         "quantity": "电流", "unit": "A", "label": "电流（Am1）"},
        {"index": 1, "port": 2, "component": "Out2", "source": "Vm2",
         "source_terminal": 3, "source_type": "Voltmeter",
         "quantity": "电压", "unit": "V", "label": "电压（Vm2）"},
        {"index": 2, "port": 3, "component": "Out3", "source": "Vm1",
         "source_terminal": 3, "source_type": "Voltmeter",
         "quantity": "电压", "unit": "V", "label": "电压（Vm1）"},
    ]


def fake_simulation(channel_count: int = 3, with_channels: bool = True,
                    sample_count: int = 400) -> dict:
    """构造假仿真数据：不经过 PLECS，只满足 analyze_waveform 的输入要求。"""

    time_data = [index * 1e-5 for index in range(sample_count)]
    values = [
        [1.0 + 0.5 * channel + 0.01 * index for index in range(sample_count)]
        for channel in range(channel_count)
    ]

    simulation = {
        "model_name": MODEL_DCDC,
        "time": time_data,
        "values": values,
        "max_step_s": None,
        "stop_time_s": None,
        "source_run_id": "v74-fake-run",
        "source_kind": "simulate",
    }

    if with_channels:
        simulation["channels"] = fake_channels()[:channel_count]

    return simulation


def read_lines(path) -> list:
    return Path(path).read_text(encoding="utf-8").splitlines()


# ---------------------------------------------------------------------------
# 第 0 组：工具注册（V7.4 新增 2 个）
# ---------------------------------------------------------------------------

section("第 0 组：工具注册")

registered = {tool.name for tool in asyncio.run(mcp_server.mcp.list_tools())}

check("工具总数不少于 16（V7.4 基线；后续版本只增不减）",
      len(registered) >= 16, "实际 %d 个" % len(registered))
check("plecs_model_status 已注册", "plecs_model_status" in registered)
check("plecs_patch_model 已注册", "plecs_patch_model" in registered)
check("旧工具没被顶掉",
      {"get_component", "set_component_parameters", "simulate_model",
       "analyze_waveform", "plecs_tune_pi"} <= registered, repr(sorted(registered)))


# ---------------------------------------------------------------------------
# 第 1 组：plecs_model_status（G2）
# ---------------------------------------------------------------------------

section("第 1 组：plecs_model_status 用 statistics 列模型")

Path(os.path.join(TMP_ROOT, "library_sample.plecs")).write_text(
    "dummy", encoding="utf-8")

proxy = use_fake_proxy(sample_statistics())
text = mcp_server.plecs_model_status()

check("statistics 被调用一次", proxy.plecs.calls == ["statistics"],
      repr(proxy.plecs.calls))
check("总数与库模型数正确",
      f"PLECS 侧共 3 个模型（其中库模型 1 个）" in text, text[:200])
check("列出模型 id 与 state", MODEL_DCDC in text and "state=idle" in text)
check("库模型被标注", "[库]" in text and "[模型]" in text)
check("路径不存在的模型被标 ✗ 并注明",
      "✗ ghost_model_v74" in text and "（文件不存在）" in text, text)
check("文件存在性统计正确", "2/3 个路径可读" in text, text[-200:])

text = mcp_server.plecs_model_status(MODEL_DCDC)

check("按 model_name 过滤只显示一个模型",
      text.count("状态：state=") == 1 and f"模型：{MODEL_DCDC}" in text, text[:200])
check("过滤时给出顶层输出通道", "顶层输出通道：" in text, text)
check("过滤时给出 Output 元件溯源", "← Output 元件" in text, text)
check("过滤时给出下一步提示", "simulate_model(model_name=" in text, text)

text = mcp_server.plecs_model_status("no_such_model_v74")

check("未命中的 model_name 报错并列出候选",
      "没有名为 no_such_model_v74 的模型" in text and MODEL_DCDC in text, text)

proxy = use_fake_proxy(ConnectionRefusedError(10061, "refused"))
text = mcp_server.plecs_model_status()

check("RPC 不可用时降级为磁盘扫描", "已降级为磁盘扫描" in text, text[:200])
check("降级时写明原因", "ConnectionRefusedError" in text, text[:300])
check("降级时明确“文件 ≠ 已载入”", "不代表 PLECS 已载入" in text, text[-300:])

proxy = use_fake_proxy({"not_models": []})
text = mcp_server.plecs_model_status()

check("返回结构异常时也降级",
      "没有返回 models 列表" in text and "已降级为磁盘扫描" in text, text[:300])

# ---------------------------------------------------------------------------
# 第 2 组：_resolve_model_file 的两级回退（G2）
# ---------------------------------------------------------------------------

section("第 2 组：_resolve_model_file 扫目录优先、statistics 兜底")

proxy = use_fake_proxy(sample_statistics())
resolved = mcp_server._resolve_model_file("BUCK")

check("目录里能找到时不问 PLECS",
      resolved == MODEL_BUCK_FILE and proxy.plecs.calls == [],
      f"{resolved!r} calls={proxy.plecs.calls!r}")

rpc_copy = os.path.join(TMP_ROOT, "v74_rpc_only_model.plecs")
shutil.copyfile(MODEL_BUCK_FILE, rpc_copy)

proxy = use_fake_proxy({"models": [
    {"id": "v74_rpc_only_model", "filename": rpc_copy,
     "state": "idle", "library": False, "age": 0.1},
]})
resolved = mcp_server._resolve_model_file("v74_rpc_only_model")

check("目录里没有时用 statistics 的路径",
      resolved is not None and os.path.normcase(resolved) == os.path.normcase(rpc_copy),
      repr(resolved))
check("兜底时确实问了 PLECS", proxy.plecs.calls == ["statistics"])

use_fake_proxy(ConnectionRefusedError(10061, "refused"))
resolved = mcp_server._resolve_model_file("definitely_absent_v74")

check("两条路都失败时返回 None", resolved is None, repr(resolved))

Path(rpc_copy).unlink()


# ---------------------------------------------------------------------------
# 第 3 组：plecs_patch_model（G5）
# ---------------------------------------------------------------------------

section("第 3 组：plecs_patch_model 只改目标 Value 行")

source_bytes = Path(MODEL_BUCK_FILE).read_bytes()
source_text = Path(MODEL_BUCK_FILE).read_text(encoding="utf-8")

out_ok = os.path.join(TMP_ROOT, "buck_patched_ok.plecs")
text = mcp_server.plecs_patch_model(
    MODEL_BUCK_FILE, {"Goto": {"Tag": "pwm_v74"}}, out_ok
)

check("写盘成功且自证无问题",
      "参数已写入新文件" in text and "✗" not in text, text)
check("输出文件存在", os.path.isfile(out_ok), out_ok)
check("源文件字节未变", Path(MODEL_BUCK_FILE).read_bytes() == source_bytes)
check("改动明细含旧值→新值", "Goto.Tag：pwm → pwm_v74" in text, text[:400])

patched = PlecsDocument.load(out_ok)

check("回读目标参数为新值",
      patched.by_name["Goto"].parameter("Tag") == "pwm_v74",
      repr(patched.by_name["Goto"].parameter("Tag")))

original = PlecsDocument.load(MODEL_BUCK_FILE)
same_params = all(
    before.parameters == patched.by_name[before.name].parameters
    for before in original.components if before.name != "Goto"
)
check("其它元件参数逐个未变", same_params)

origin_lines = source_text.splitlines()
patched_lines = read_lines(out_ok)
diff_index = [index for index, (a, b)
              in enumerate(zip(origin_lines, patched_lines)) if a != b]

check("只有 1 行文本变化", len(diff_index) == 1, repr(diff_index))
check("变化行落在 Goto 元件块内",
      all(original.by_name["Goto"].start_line <= index
          <= original.by_name["Goto"].end_line for index in diff_index),
      f"diff={diff_index} block={original.by_name['Goto'].start_line}"
      f"..{original.by_name['Goto'].end_line}")

out_num = os.path.join(TMP_ROOT, "buck_patched_num.plecs")
text = mcp_server.plecs_patch_model(
    MODEL_BUCK_FILE, {"Sum1": {"IconShape": 2}}, out_num
)

check("数值型新值被写成文本",
      "Sum1.IconShape：1 → 2" in text
      and PlecsDocument.load(out_num).by_name["Sum1"].parameter("IconShape") == "2",
      text[:300])

# ---- 拒绝/整体不写的四种情况 ----

out_missing = os.path.join(TMP_ROOT, "should_not_exist_1.plecs")
text = mcp_server.plecs_patch_model(
    MODEL_BUCK_FILE, {"NoSuchComponent": {"Tag": "x"}}, out_missing
)

check("元件名不存在时报错", "找不到" in text and "NoSuchComponent" in text, text[:300])
check("元件名不存在时不产出文件", not os.path.exists(out_missing))

out_missing = os.path.join(TMP_ROOT, "should_not_exist_2.plecs")
text = mcp_server.plecs_patch_model(
    MODEL_BUCK_FILE, {"Goto": {"NoSuchParam": "x"}}, out_missing
)

check("参数名不存在时报错", "没有参数" in text and "NoSuchParam" in text, text[:300])
check("参数名不存在时不产出文件", not os.path.exists(out_missing))

text = mcp_server.plecs_patch_model(
    MODEL_BUCK_FILE, {"Goto": {"Tag": "x"}}, MODEL_BUCK_FILE
)

check("输出与源相同时拒绝",
      "拒绝执行" in text and "绝不覆盖" in text, text[:300])
check("拒绝后源文件字节仍未变", Path(MODEL_BUCK_FILE).read_bytes() == source_bytes)

out_exists = os.path.join(TMP_ROOT, "buck_patched_exists.plecs")
Path(out_exists).write_text("sentinel", encoding="utf-8")
text = mcp_server.plecs_patch_model(
    MODEL_BUCK_FILE, {"Goto": {"Tag": "pwm_v74"}}, out_exists
)

check("未授权覆盖时拒绝", "已存在" in text and "overwrite=True" in text, text[:300])
check("拒绝覆盖时目标文件未被改写",
      Path(out_exists).read_text(encoding="utf-8") == "sentinel")

text = mcp_server.plecs_patch_model(
    MODEL_BUCK_FILE, {"Goto": {"Tag": "pwm_v74"}}, out_exists, overwrite=True
)

check("显式 overwrite 后可以写入",
      "参数已写入新文件" in text and
      PlecsDocument.load(out_exists).by_name["Goto"].parameter("Tag") == "pwm_v74",
      text[:300])

# ---- 输入校验 ----

cases = [
    ("空 changes", {}),
    ("换行新值", {"Goto": {"Tag": "a\nb"}}),
    ("空新值", {"Goto": {"Tag": "  "}}),
    ("元件名带前缀", {"BUCK/Goto": {"Tag": "x"}}),
]

for label, changes in cases:
    text = mcp_server.plecs_patch_model(
        MODEL_BUCK_FILE, changes, os.path.join(TMP_ROOT, "bad_changes.plecs")
    )
    check("%s 被判为参数无效" % label, "参数无效" in text, text[:200])

text = mcp_server.plecs_patch_model(
    os.path.join(TMP_ROOT, "not_a_model.txt"), {"Goto": {"Tag": "x"}}
)
check("非 .plecs 源文件被拒", "参数无效" in text, text[:200])

default_path = mcp_server._patch_output_path(MODEL_BUCK_FILE)
check("默认输出落在 results/TEST 且带时间戳",
      os.path.dirname(default_path) == mcp_server.PATCH_DEFAULT_DIR
      and os.path.basename(default_path).startswith("BUCK_patched_"),
      default_path)
check("默认输出不会被误创建", not os.path.exists(default_path))


# ---------------------------------------------------------------------------
# 第 3.5 组：元件名里的换行两种写法（真实换行 / 字面 \n）
# ---------------------------------------------------------------------------

section("第 3.5 组：PID 元件的换行名两种写法互认")

pid_real = "Continuous PID\nController1"      # 来自 XML-RPC 的写法
pid_escaped = "Continuous PID\\nController1"   # 来自 .plecs 文件的写法

out_real = os.path.join(TMP_ROOT, "dcdc_pid_real.plecs")
out_escaped = os.path.join(TMP_ROOT, "dcdc_pid_escaped.plecs")
dcdc_bytes = Path(MODEL_DCDC_FILE).read_bytes()

text_real = mcp_server.plecs_patch_model(
    MODEL_DCDC_FILE, {pid_real: {"kp": "0.0731"}}, out_real
)
text_escaped = mcp_server.plecs_patch_model(
    MODEL_DCDC_FILE, {pid_escaped: {"kp": "0.0731"}}, out_escaped
)

check("真实换行写法能定位到元件",
      "参数已写入新文件" in text_real and "✗" not in text_real, text_real[:300])
check("字面 \\n 写法也能定位到元件",
      "参数已写入新文件" in text_escaped and "✗" not in text_escaped,
      text_escaped[:300])
check("两种写法产出完全相同的文件",
      Path(out_real).read_bytes() == Path(out_escaped).read_bytes())
check("回读 kp 为新值",
      PlecsDocument.load(out_real).by_name[pid_escaped].parameter("kp") == "0.0731")
check("源模型字节未变", Path(MODEL_DCDC_FILE).read_bytes() == dcdc_bytes)

text = mcp_server.plecs_patch_model(
    MODEL_DCDC_FILE, {"双向DCDC/R1": {"R": "0.35"}},
    os.path.join(TMP_ROOT, "bad_prefix.plecs")
)
check("带模型前缀的写法仍被拒", "参数无效" in text, text[:200])


# ---------------------------------------------------------------------------
# 第 4 组：analyze_waveform 按名选通道（G6a）
# ---------------------------------------------------------------------------

section("第 4 组：analyze_waveform 支持按信号名选通道")

mcp_server.latest_simulation = fake_simulation()

text_by_index = mcp_server.analyze_waveform(1)
text_by_name = mcp_server.analyze_waveform(0, channel="Vm2")

check("按名命中通道 2 并写明选择过程",
      "通道选择：按名 'Vm2' 命中通道 2" in text_by_name, text_by_name[:300])
check("按名覆盖了 channel_index",
      "分析通道：2" in text_by_name, text_by_name[:200])

strip = lambda body: [line for line in body.splitlines()
                      if not line.startswith("通道选择：")]

check("按名与按索引的数值行完全一致",
      strip(text_by_index) == strip(text_by_name))

text = mcp_server.analyze_waveform(0, channel="am1")

check("按名不区分大小写", "命中通道 1" in text, text[:300])

text = mcp_server.analyze_waveform(channel="电流")

check("物理量唯一时可以命中", "命中通道 1" in text, text[:300])

text = mcp_server.analyze_waveform(channel="电压")

check("物理量不唯一时报歧义",
      "匹配到 2 个" in text and "无法确定" in text, text[:400])
check("歧义时列出全部候选",
      "通道 2（电压" in text and "通道 3（电压" in text, text)

text = mcp_server.analyze_waveform(channel="Am9")

check("未命中时报错并列出候选",
      "没有通道叫 'Am9'" in text and "通道 1（电流" in text, text[:400])

text = mcp_server.analyze_waveform(0, channel="  ")

check("空信号名被判无效", "参数无效" in text, text[:200])

mcp_server.latest_simulation = fake_simulation(with_channels=False)
text = mcp_server.analyze_waveform(channel="Am1")

check("没有通道语义时给出明确提示",
      "没有通道语义" in text and "channel_index" in text, text[:400])
check("补算失败时留下标记，不重复解析 .plecs",
      bool(mcp_server.latest_simulation.get("channel_meta_note")),
      repr(mcp_server.latest_simulation.get("channel_meta_note")))

text = mcp_server.analyze_waveform(2)

check("无语义时按索引分析仍可用",
      "分析通道：3" in text and "通道选择" not in text, text[:300])

mcp_server.latest_simulation = fake_simulation()
text = mcp_server.analyze_waveform(9)

check("索引越界时列出有效范围", "有效索引为 0～2" in text, text[:200])

# 历史记录（V7.3 之前保存的）没带通道语义：按名查询时就地补算一次
legacy = {
    "model_name": LEGACY_MODEL,
    "model_file": LEGACY_MODEL_FILE,
    "time": [index * 1e-5 for index in range(400)],
    "values": [[12.0 + 0.001 * index for index in range(400)]],
    "source_run_id": "v74-legacy-run",
    "source_kind": "restore",
}

mcp_server.latest_simulation = legacy
text = mcp_server.analyze_waveform(channel="BUCK_Vm1")

check("旧记录缺语义时按名查询就地补算",
      "命中通道 1" in text and "电压, V" in text, text[:400])
check("补算结果写回内存数据",
      len(mcp_server.latest_simulation.get("channels") or []) == 1,
      repr(mcp_server.latest_simulation.get("channels"))[:200])


# ---------------------------------------------------------------------------
# 第 5 组：metrics.resolve_channels + analyse、engine 通道接入（G6b）
# ---------------------------------------------------------------------------

section("第 5 组：整定引擎按通道语义取数")


def run_with(channels, channel_count=3) -> dict:
    run = fake_simulation(channel_count=channel_count,
                          with_channels=channels is not None)

    if channels is None:
        run.pop("channels", None)
    else:
        run["channels"] = channels

    return run


mapping, notes = tuning_metrics.resolve_channels(run_with(fake_channels()))

check("语义一致时映射为 0/1/2",
      mapping == {"i_ch": 0, "v_ch": 1, "lv_ch": 2}, repr(mapping))
check("语义一致时没有修正说明", notes == [], repr(notes))

swapped = [
    {"quantity": "电压"}, {"quantity": "电流"}, {"quantity": "电压"},
]
mapping, notes = tuning_metrics.resolve_channels(run_with(swapped))

check("电流通道按语义修正为 ch1", mapping.get("i_ch") == 1, repr(mapping))
check("电压通道按语义修正为 ch0", mapping.get("v_ch") == 0, repr(mapping))
check("修正原因写进说明",
      any("电流通道按语义修正" in note for note in notes), repr(notes))

mapping, notes = tuning_metrics.resolve_channels(run_with(None))

check("无通道语义时映射为空（退回硬编码）", mapping == {}, repr(mapping))
check("无通道语义时写明退回原因",
      any("硬编码" in note for note in notes), repr(notes))

mismatch = run_with(fake_channels(), channel_count=3)
mismatch["values"] = mismatch["values"][:2]
mapping, notes = tuning_metrics.resolve_channels(mismatch)

check("语义条数与通道数不符时放弃语义", mapping == {}, repr(mapping))
check("条数不符时写明原因",
      any("不一致" in note for note in notes), repr(notes))

run = run_with(fake_channels())
default_metrics = tuning_metrics.analyse(run)
remapped_metrics = tuning_metrics.analyse(run, None, {"i_ch": 1, "v_ch": 0, "lv_ch": 2})

check("channel_map 真的改变了取数的通道",
      default_metrics["i_full_filt_pp"] != remapped_metrics["i_full_filt_pp"]
      or default_metrics["V_tail_mean"] != remapped_metrics["V_tail_mean"],
      "%r vs %r" % (default_metrics["V_tail_mean"], remapped_metrics["V_tail_mean"]))

out_of_range = tuning_metrics.analyse(run, None, {"i_ch": 7, "v_ch": -1, "lv_ch": 9})

check("越界映射自动退回硬编码而不是抛异常",
      out_of_range["V_tail_mean"] == default_metrics["V_tail_mean"]
      and out_of_range["i_full_filt_pp"] == default_metrics["i_full_filt_pp"])

legacy_runs = [run_with(None), run_with(None, channel_count=2)]
legacy_ok = all(
    tuning_metrics.analyse(item)["samples"] > 0 for item in legacy_runs
)
check("历史 run（无 channels / 2 通道）仍能算指标", legacy_ok)


class FakeBridge:
    """只记录 analyze 的通道号，不连 PLECS。"""

    def __init__(self):
        self.calls = []

    async def analyze(self, channel_index, steady_window_s=0.002):
        self.calls.append(channel_index)
        return {"text": "ok ch%d" % channel_index}


tuner = object.__new__(tuning_engine.AutoTuner)
tuner._bridge = FakeBridge()
tuner._channel_map = {"i_ch": 1, "v_ch": 0, "lv_ch": 2}
tuner._channel_notes = ["电流通道按语义修正：ch0 → ch1"]

analysis = asyncio.run(tuner._mcp_analysis())

check("engine 用映射后的通道做交叉校验",
      tuner._bridge.calls == [1, 0, 2], repr(tuner._bridge.calls))
check("engine 的交叉校验结果按实际通道命名",
      set(analysis) == {"iL_ch1", "VHV_ch0", "Vl_ch2"}, repr(sorted(analysis)))

mapping_text = tuner._channel_mapping_text()

check("结论里写明实际使用的通道",
      "ch1=电感电流" in mapping_text and "ch0=母线电压" in mapping_text,
      mapping_text)
check("结论里写明语义已被采纳",
      "已由仿真数据的通道语义" in mapping_text and "电流通道按语义修正" in mapping_text,
      mapping_text)

tuner._channel_map = {}
tuner._channel_notes = ["仿真数据没有通道语义，通道映射沿用 V3.3 硬编码"]

mapping_text = tuner._channel_mapping_text()

check("无语义时结论如实写明退回硬编码",
      "按 V3.3 硬编码读取" in mapping_text
      and "ch0=电感电流" in mapping_text, mapping_text)
check("无语义时不谎称已核对",
      "已由仿真数据的通道语义" not in mapping_text, mapping_text)

tuner._bridge = FakeBridge()
asyncio.run(tuner._mcp_analysis())

check("无语义时交叉校验退回 0/1/2",
      tuner._bridge.calls == [0, 1, 2], repr(tuner._bridge.calls))


# ---------------------------------------------------------------------------
# 收尾：恢复被改动的模块状态
# ---------------------------------------------------------------------------

mcp_server.proxy = _ORIGINAL_PROXY
mcp_server.latest_simulation = _ORIGINAL_LATEST

if Path(MODEL_BUCK_FILE).read_bytes() != source_bytes:
    FAILED.append("收尾检查：BUCK.plecs 被改动")
    print("  [失败] 收尾检查：BUCK.plecs 被改动")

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
