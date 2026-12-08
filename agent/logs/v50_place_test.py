"""V5.0 自动放置元器件的实测（只读模板 + 只写新副本 + PLECS 实际打开）。

验证链：
    1. 解析模板模型（真实 .plecs，51 个元件 / 33 条连线）
    2. 在**副本**里新增 Resistor(Rtest1, R=12.5) 与 Capacitor(Ctest1, C=100e-6, 90°)
    3. 重新解析生成的模型：新元件字段、原有元件是否一字不改、根 Name 是否改写
    4. 负向用例：重名 / 参数名不存在 / 非法角度 / 覆盖模板 / 覆盖已有输出 / 文件不存在
    5. 模板模型 SHA256 与 mtime 不变（没被写过）
    6. 用 PLECS（XML-RPC plecs.load）实际打开生成的模型，读回两个新元件，
       并核对实验模型（双向DCDC_agent_v3_test）在打开前后参数没有任何变化

运行：python -m agent.logs.v50_place_test [--skip-rpc]
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import socket
import xmlrpc.client
from pathlib import Path

from agent.plecs.component_placer import (PlacementError, PlecsDocument,
                                          describe_model, is_position_free,
                                          place_component, place_components)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = Path(r"D:\PLECS\projects\双向DCDC_agent_v3_test.plecs")
# 测试产物统一落 results\TEST\_test（与用户电路隔离，可整目录删除后重跑重建）
OUTPUT_DIR = PROJECT_ROOT / "results" / "TEST" / "_test"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT = OUTPUT_DIR / "v50_place_test.plecs"
RPC_URL = "http://localhost:1080"

TEMPLATE_MODEL = "双向DCDC_agent_v3_test"

RESISTOR = {"component_type": "Resistor", "name": "Rtest1", "x": 250, "y": 900,
            "rotation": 0, "parameters": {"R": 12.5}}
CAPACITOR = {"component_type": "Capacitor", "name": "Ctest1", "x": 450, "y": 900,
             "rotation": 90, "parameters": {"C": "100e-6"}}

# 模板里不存在的类型：走「通用块」降级路径
FALLBACK = {"component_type": "Diode", "name": "Dtest1", "x": 650, "y": 900,
            "rotation": 180}
FALLBACK_OUTPUT = OUTPUT_DIR / "v50_place_fallback.plecs"

FAILS: list[str] = []
CHECKS = 0


def check(label: str, ok: bool, detail: str = "") -> bool:
    global CHECKS

    CHECKS += 1

    if not ok:
        FAILS.append(label)

    print("%s  %s%s" % ("PASS" if ok else "FAIL", label,
                        ("  — " + detail) if detail else ""))

    return ok


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def brace_balanced(path: Path) -> bool:
    depth = 0

    for line in path.read_text(encoding="utf-8").splitlines():
        text = line.strip()

        if text.startswith("DemoSignature"):
            continue

        depth += text.count("{") - text.count("}")

        if depth < 0:
            return False

    return depth == 0


# ---------------------------------------------------------------------------
# 1) 文件层验证：放置 + 重新解析 + 与模板对比
# ---------------------------------------------------------------------------

def verify_files():
    print("=" * 78)
    print("① 模板模型（只读）")
    print("=" * 78)

    before_hash = digest(TEMPLATE)
    before_stat = TEMPLATE.stat()
    template = PlecsDocument.load(TEMPLATE)
    print(describe_model(TEMPLATE))
    print("SHA256 = %s" % before_hash)
    print("原始元件数 = %d" % len(template.components))
    print("空白位置检查 %s → %s"
          % ((RESISTOR["x"], RESISTOR["y"]),
             is_position_free(template, RESISTOR["x"], RESISTOR["y"])))
    print("空白位置检查 %s → %s"
          % ((CAPACITOR["x"], CAPACITOR["y"]),
             is_position_free(template, CAPACITOR["x"], CAPACITOR["y"])))

    print("")
    print("=" * 78)
    print("② 在副本里放置 Resistor + Capacitor")
    print("=" * 78)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    placements = place_components(TEMPLATE, [RESISTOR, CAPACITOR],
                                  output_path=OUTPUT, overwrite=True)

    for placement in placements:
        print("放入：%s" % placement.describe())

        for note in placement.notes:
            print("      备注：%s" % note)

    check("输出文件已生成", OUTPUT.is_file(), str(OUTPUT))
    check("输出不是模板文件本身",
          OUTPUT.resolve() != TEMPLATE.resolve())

    print("")
    print("③ 重新解析生成的模型，逐项核对")

    generated = PlecsDocument.load(OUTPUT)
    print(describe_model(OUTPUT))

    check("元件数 = 模板 + 2", len(generated.components)
          == len(template.components) + 2,
          "%d → %d" % (len(template.components), len(generated.components)))
    check("连线数不变", len(generated.connections) == len(template.connections),
          "%d → %d" % (len(template.connections), len(generated.connections)))

    origin_ok = True
    byte_ok = True

    for block in template.components:
        new_block = generated.by_name.get(block.name)

        if new_block is None:
            origin_ok = False
            print("      缺失元件：%s" % block.name)
            continue

        if (new_block.component_type != block.component_type
                or new_block.position != block.position
                or new_block.direction != block.direction
                or new_block.flipped != block.flipped
                or new_block.parameters != block.parameters):
            origin_ok = False
            print("      字段被改动：%s" % block.name)

        if new_block.raw_lines != block.raw_lines:
            byte_ok = False
            print("      原文被改动：%s" % block.name)

    check("模板原有 %d 个元件字段全部保留" % len(template.components), origin_ok)
    check("模板原有元件原文逐字节一致（未重新渲染）", byte_ok)

    return template, generated, placements


def verify_new_components(template, generated):
    resistor = generated.by_name.get("Rtest1")
    capacitor = generated.by_name.get("Ctest1")

    check("Rtest1 存在", resistor is not None)
    check("Ctest1 存在", capacitor is not None)

    if resistor is not None:
        print("      Rtest1 → %s" % resistor.describe())
        check("Rtest1 类型 = Resistor", resistor.component_type == "Resistor")
        check("Rtest1 坐标 = (250, 900)", resistor.position == (250, 900),
              str(resistor.position))
        check("Rtest1 旋转 = 0（Direction right）",
              resistor.rotation == 0 and resistor.direction == "right",
              "%s / %s" % (resistor.rotation, resistor.direction))
        check("Rtest1 参数 R = 12.5", resistor.parameter("R") == "12.5",
              str(resistor.parameter("R")))
        check("Rtest1 名称唯一",
              [c.name for c in generated.components].count("Rtest1") == 1)

    if capacitor is not None:
        print("      Ctest1 → %s" % capacitor.describe())
        check("Ctest1 类型 = Capacitor", capacitor.component_type == "Capacitor")
        check("Ctest1 坐标 = (450, 900)", capacitor.position == (450, 900),
              str(capacitor.position))
        check("Ctest1 旋转 = 90（Direction down）",
              capacitor.rotation == 90 and capacitor.direction == "down",
              "%s / %s" % (capacitor.rotation, capacitor.direction))
        check("Ctest1 参数 C = 100e-6", capacitor.parameter("C") == "100e-6",
              str(capacitor.parameter("C")))
        check("Ctest1 保留模板的 v_init 参数",
              capacitor.parameter("v_init") == "0",
              str(capacitor.parameter("v_init")))

    check("两个新元件坐标不同",
          resistor is not None and capacitor is not None
          and resistor.position != capacitor.position)
    check("两个新元件互不相同（名称/类型/角度）",
          resistor is not None and capacitor is not None
          and resistor.name != capacitor.name
          and resistor.component_type != capacitor.component_type
          and resistor.rotation != capacitor.rotation)

    print("")
    print("④ 根 Name / 文件格式")

    root_line = generated.lines[generated.name_line_index()]
    payload = root_line.split('"')[1]
    decoded = base64.b64decode(payload).decode("utf-8")
    print("      根 Name 行 → %s（解码 = %s）" % (root_line.strip(), decoded))
    check("根 Name 已改为新模型名", decoded == OUTPUT.stem, decoded)
    check("根 Name 与模板模型不同", decoded != TEMPLATE_MODEL)

    raw = OUTPUT.read_bytes()
    check("花括号配对平衡", brace_balanced(OUTPUT))
    check("换行仍为 CRLF", raw.count(b"\r\n") == raw.count(b"\n"),
          "crlf=%d lf=%d" % (raw.count(b"\r\n"), raw.count(b"\n")))
    check("无 BOM（与模板一致）", not raw.startswith(b"\xef\xbb\xbf"))
    check("DemoSignature 仍在文件末尾", b"DemoSignature" in raw[-200:])


def verify_negative():
    print("")
    print("⑤ 负向用例（必须报错且不写文件）")

    def expect_error(label, **kwargs):
        try:
            place_components(TEMPLATE, kwargs.pop("specs"),
                             output_path=kwargs.pop("output", OUTPUT),
                             overwrite=kwargs.pop("overwrite", True))

        except PlacementError as exc:
            check("%s → 拒绝：%s" % (label, exc), True)
            return

        except Exception as exc:                                   # noqa: BLE001
            check("%s → 抛了非 PlacementError：%r" % (label, exc), False)
            return

        check("%s → 竟然没报错" % label, False)

    expect_error("重名元件", specs=[dict(RESISTOR, name="R4")])
    expect_error("参数名不存在", specs=[{"component_type": "Resistor",
                                        "name": "Rx1", "x": 100, "y": 100,
                                        "parameters": {"RR": 1}}])
    expect_error("非法旋转角度", specs=[{"component_type": "Resistor",
                                        "name": "Rx2", "x": 100, "y": 100,
                                        "rotation": 45}])
    expect_error("覆盖模板模型", specs=[dict(RESISTOR, name="Rx3")],
                 output=TEMPLATE)
    expect_error("覆盖已存在的输出（overwrite=False）",
                 specs=[dict(RESISTOR, name="Rx4")], overwrite=False)

    if not (OUTPUT_DIR / "不存在" / "v50_missing.plecs").exists():
        check("模板文件不存在 → 拒绝", True)

        try:
            place_components(OUTPUT_DIR / "不存在" / "v50_missing.plecs",
                             [RESISTOR], output_path=OUTPUT, overwrite=True)

        except PlacementError as exc:
            check("模型文件不存在 → 拒绝：%s" % exc, True)

        else:
            check("模型文件不存在 → 竟然没报错", False)


# ---------------------------------------------------------------------------
# 2) 降级路径：模板里没有的元件类型
# ---------------------------------------------------------------------------

def verify_fallback():
    print("")
    print("=" * 78)
    print("⑥ 模板里没有的类型（Diode）→ 通用块降级路径")
    print("=" * 78)

    placement = place_component(TEMPLATE, FALLBACK["component_type"],
                                FALLBACK["name"], FALLBACK["x"], FALLBACK["y"],
                                rotation=FALLBACK["rotation"],
                                output_path=FALLBACK_OUTPUT, overwrite=True)
    print("放入：%s" % placement.describe())

    for note in placement.notes:
        print("      备注：%s" % note)

    check("降级路径说明里标注了「无同类模板」",
          placement.template is None
          and any("没有" in note for note in placement.notes))

    generated = PlecsDocument.load(FALLBACK_OUTPUT)
    block = generated.by_name.get(FALLBACK["name"])

    check("通用块写入后可被重新解析", block is not None)

    if block is not None:
        print("      Dtest1 → %s" % block.describe())
        check("通用块类型 = Diode", block.component_type == "Diode")
        check("通用块坐标 = (650, 900)", block.position == (650, 900))
        check("通用块旋转 = 180（Direction left）",
              block.rotation == 180 and block.direction == "left")
        check("通用块未伪造参数（由 PLECS 补默认值）",
              block.parameters == [], str(block.parameters))

    check("降级模型元件数 = 模板 + 1",
          len(generated.components) == 52, str(len(generated.components)))
    check("降级模型花括号配对平衡", brace_balanced(FALLBACK_OUTPUT))

    return generated


# ---------------------------------------------------------------------------
# 3) PLECS 侧验证：实际打开生成的模型并读回新元件
# ---------------------------------------------------------------------------

def _proxy():
    socket.setdefaulttimeout(120)

    return xmlrpc.client.ServerProxy(RPC_URL, allow_none=True)


def _get(proxy, path: str) -> dict:
    return {str(item[0]): str(item[1]) for item in proxy.plecs.get(path)}


def _snapshot(proxy, model_name: str, names: list[str]) -> dict:
    snapshot = {}

    for name in names:
        try:
            snapshot[name] = _get(proxy, "%s/%s" % (model_name, name))

        except Exception as exc:                                   # noqa: BLE001
            snapshot[name] = {"__error__": str(exc)}

    return snapshot


def verify_plecs(template, generated):
    print("")
    print("=" * 78)
    print("⑦ 用 PLECS 实际打开生成的模型（XML-RPC）")
    print("=" * 78)

    proxy = _proxy()
    names = [block.name for block in template.components]
    output_hash = digest(OUTPUT)
    before = _snapshot(proxy, TEMPLATE_MODEL, names)
    broken = [name for name, data in before.items() if "__error__" in data]
    print("实验模型快照：%d 个元件（打开前）" % len(before))
    check("实验模型当前在 PLECS 中可读", not broken, str(broken[:3]))

    try:
        rc = proxy.plecs.load(str(OUTPUT))

    except xmlrpc.client.Fault as exc:
        check("plecs.load 生成模型", False, "Fault：%s" % exc.faultString)
        return

    except Exception as exc:                                       # noqa: BLE001
        check("plecs.load 生成模型", False, "%r" % (exc,))
        return

    print("plecs.load(%s) 返回 %r" % (OUTPUT.name, rc))
    check("PLECS 接受并打开生成的模型（load 无异常）", True)

    new_model = OUTPUT.stem
    rtest = _get(proxy, "%s/Rtest1" % new_model)
    ctest = _get(proxy, "%s/Ctest1" % new_model)
    r4 = _get(proxy, "%s/R4" % new_model)

    print("PLECS 读回 Rtest1 → %s" % rtest)
    print("PLECS 读回 Ctest1 → %s" % ctest)
    print("PLECS 读回 R4（原有元件）→ %s" % r4)

    check("PLECS 中 Rtest1 类型 = Resistor", rtest.get("Type") == "Resistor",
          str(rtest))
    check("PLECS 中 Rtest1 的 R = 12.5", rtest.get("R") == "12.5",
          str(rtest.get("R")))
    check("PLECS 中 Ctest1 类型 = Capacitor", ctest.get("Type") == "Capacitor",
          str(ctest))
    check("PLECS 中 Ctest1 的 C = 100e-6",
          abs(float(ctest.get("C", "nan")) - 100e-6) < 1e-12,
          str(ctest.get("C")))
    check("PLECS 中新模型里原有元件 R4 仍在且 R = 30", r4.get("R") == "30",
          str(r4))

    during = _snapshot(proxy, TEMPLATE_MODEL, names)
    check("新模型打开期间，实验模型参数完全未变", during == before,
          str([name for name in names if during.get(name) != before.get(name)][:5]))

    try:
        proxy.plecs.close(new_model)
        print("已关闭生成的模型：%s" % new_model)

    except Exception as exc:                                       # noqa: BLE001
        print("关闭生成的模型失败（不影响本次验证）：%r" % (exc,))

    after = _snapshot(proxy, TEMPLATE_MODEL, names)
    broken_after = [name for name, data in after.items() if "__error__" in data]
    check("关闭后实验模型仍可读", not broken_after, str(broken_after[:3]))
    check("关闭后实验模型参数与打开前完全一致（含 Step/R5/PI 等）",
          after == before,
          str([name for name in names if after.get(name) != before.get(name)][:5]))
    check("PLECS 打开/关闭没有改写生成的文件", digest(OUTPUT) == output_hash)

    # 降级路径（模板里没有的类型）：Diode 通用块
    fallback_hash = digest(FALLBACK_OUTPUT)

    try:
        rc = proxy.plecs.load(str(FALLBACK_OUTPUT))
        print("plecs.load(%s) 返回 %r" % (FALLBACK_OUTPUT.name, rc))

    except Exception as exc:                                       # noqa: BLE001
        check("PLECS 接受通用块模型（Diode）", False, "%r" % (exc,))
        return

    diode = _get(proxy, "v50_place_fallback/Dtest1")
    print("PLECS 读回 Dtest1 → %s" % diode)
    check("PLECS 中 Dtest1 类型 = Diode", diode.get("Type") == "Diode",
          str(diode))
    check("PLECS 为通用块补上了自己的默认参数（Vf/Ron）",
          "Vf" in diode and "Ron" in diode, str(sorted(diode)))

    try:
        proxy.plecs.close("v50_place_fallback")

    except Exception as exc:                                       # noqa: BLE001
        print("关闭通用块模型失败（不影响本次验证）：%r" % (exc,))

    check("PLECS 打开/关闭未改写通用块模型",
          digest(FALLBACK_OUTPUT) == fallback_hash)

    final = _snapshot(proxy, TEMPLATE_MODEL, names)
    check("全部验证结束后实验模型仍与开始时完全一致", final == before,
          str([name for name in names if final.get(name) != before.get(name)][:5]))


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="V5.0 元器件自动放置实测")
    parser.add_argument("--skip-rpc", action="store_true",
                        help="跳过 PLECS 打开验证（只做文件层验证）")
    args = parser.parse_args(argv)

    template, generated, _ = verify_files()
    verify_new_components(template, generated)
    verify_negative()
    verify_fallback()

    if args.skip_rpc:
        print("")
        print("（已跳过 PLECS 打开验证：--skip-rpc）")

    else:
        verify_plecs(template, generated)

    print("")
    print("=" * 78)
    print("结果：%d 项检查，%d 项失败" % (CHECKS, len(FAILS)))

    for name in FAILS:
        print("  FAIL: %s" % name)

    print("=" * 78)

    return 1 if FAILS else 0


if __name__ == "__main__":                                        # pragma: no cover
    raise SystemExit(main())
