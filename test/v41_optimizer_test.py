"""V4.1 优化器包逻辑测试（不连 PLECS、不调 LLM）。

覆盖：
    1. pi_calculator：公式数值、单位检查、零值/缺失参数、适用条件、plant 模式；
    2. knowledge    ：知识条目齐备、可筛选、不是超长 Prompt、无硬编码电路参数；
    3. goal_parser  ：中文一句话目标 → 结构化目标（含未提到时的默认行为）；
    4. memory       ：落盘/重读/去重/损坏行容错/给 LLM 的记忆上下文；
    5. 集成约定     ：engine 的 SYSTEM_PROMPT 只引用模块、不内嵌公式；
                      V4.0 兼容层 agent.tuning.theory 与新模块结果一致。

运行：
    python test/v41_optimizer_test.py
"""

from __future__ import annotations

import json
import math
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent.optimizer import (CircuitParams, ExperimentMemory, PIFormulaError,  # noqa: E402
                             compute_pi, knowledge, parse_goal,
                             render_result)
from agent.optimizer import pi_calculator                             # noqa: E402
from agent.tuning import engine as engine_module                      # noqa: E402
from agent.tuning.theory import compute_design                        # noqa: E402
from agent.tuning.theory import Circuit as LegacyCircuit              # noqa: E402

PASS = 0
FAIL = 0

# 双向DCDC 模型的真实电路数值（来自 MCP get_component 读取，仅用于测试对照）
MODEL = dict(L=220e-6, r=0.02, C=470e-6, R=30.0, vin=21.5528,
             vout=59.9697, fsw=20000.0)


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL

    if ok:
        PASS += 1
        print("  [PASS] %s %s" % (name, detail))
    else:
        FAIL += 1
        print("  [FAIL] %s %s" % (name, detail))


def near(a, b, tol: float = 1e-9) -> bool:
    if a is None or b is None:
        return a is b

    return abs(float(a) - float(b)) <= tol * max(1.0, abs(float(b)))


def circuit(**override) -> CircuitParams:
    values = dict(MODEL)
    values.update(override)

    return CircuitParams(L_h=values["L"], r_ohm=values["r"], C_f=values["C"],
                         R_ohm=values["R"], v_in_v=values["vin"],
                         f_sw_hz=values["fsw"], v_out_v=values["vout"])



def test_pi_calculator() -> None:
    print("\n[1] pi_calculator：公式、单位与适用条件")

    result = compute_pi(circuit(), fc_i_hz=1000.0, fc_v_hz=100.0)

    kp_i = 2 * math.pi * 1000.0 * MODEL["L"] / MODEL["vin"]
    ki_i = kp_i * MODEL["r"] / MODEL["L"]
    kp_v = 2 * math.pi * 100.0 * MODEL["C"]
    ki_v = kp_v / (MODEL["R"] * MODEL["C"])

    check("电流环 Kp = 2π·fc_i·L/Vin", near(result.kp_i, kp_i, 1e-5),
          "%.7g" % result.kp_i)
    check("电流环 Ki = Kp·r/L", near(result.ki_i, ki_i, 1e-5),
          "%.7g" % result.ki_i)
    check("电压环 Kp = 2π·fc_v·C", near(result.kp_v, kp_v, 1e-5),
          "%.7g" % result.kp_v)
    check("电压环 Ki = Kp/(R·C)", near(result.ki_v, ki_v, 1e-5),
          "%.7g" % result.ki_v)
    check("critical 检查全部通过", result.critical_ok(),
          "；".join(c["name"] for c in result.failed()))
    check("单位表齐全（H/F/Ω/Hz）",
          {"H", "F", "Ω", "Hz"} <= set(result.units.values()),
          str(sorted(set(result.units.values()))))
    check("适用条件三段非空",
          all(result.apply_conditions.get(k)
              for k in ("shared", "current", "voltage")),
          "shared=%d current=%d voltage=%d"
          % (len(result.apply_conditions["shared"]),
             len(result.apply_conditions["current"]),
             len(result.apply_conditions["voltage"])))
    check("工作模式判定为 boost_ccm",
          result.derived["operation_mode"] == "boost_ccm",
          str(result.derived["operation_mode"]))
    check("RHP 零点被算出且高于 2×fc_i",
          result.derived["boost_rhp_zero_hz"] > 2 * 1000.0,
          "%.4g Hz" % result.derived["boost_rhp_zero_hz"])
    check("报告包含公式与适用条件",
          any("Kp_i" in line for line in render_result(result))
          and any("适用条件" in line for line in render_result(result)))

    boost = compute_pi(circuit(), fc_i_hz=1000.0, fc_v_hz=100.0, plant="vout")
    check("plant=vout 时 Kp_i 按 Vout 折算",
          near(boost.kp_i, kp_i * MODEL["vin"] / MODEL["vout"], 1e-5),
          "%.7g vs %.7g" % (boost.kp_i, kp_i * MODEL["vin"] / MODEL["vout"]))
    check("plant 与实际工作模式不一致时给出提醒",
          any("boost_ccm" in w for w in result.warnings),
          (result.warnings[0][:40] if result.warnings else "-"))
    check("给出另一种参考电压下的对照值",
          result.alternate is not None
          and near(result.alternate["current"]["kp"], boost.kp_i, 1e-5),
          str((result.alternate or {}).get("current")))

    try:
        compute_pi(circuit(vout=None), plant="vout")
        check("缺 Vout + plant=vout 抛 PIFormulaError", False)

    except PIFormulaError as exc:
        check("缺 Vout + plant=vout 抛 PIFormulaError", "Vout" in str(exc),
              str(exc)[:40])

    for label, override, must in (
        ("L=0", dict(L=0.0), "电感量"),
        ("C<0", dict(C=-1e-6), "母线电容"),
        ("R=0", dict(R=0.0), "负载等效电阻"),
        ("Vin=0", dict(vin=0.0), "输入侧电压"),
        ("fsw=NaN", dict(fsw=float("nan")), "开关频率"),
        ("r=0（Ki 会退化为 0）", dict(r=0.0), "ESR"),
        ("L 量级像单位写错（220 H）", dict(L=220.0), "电感量"),
    ):
        try:
            compute_pi(circuit(**override))
            check("%s → 抛 PIFormulaError" % label, False)

        except PIFormulaError as exc:
            check("%s → 抛 PIFormulaError" % label, must in str(exc),
                  str(exc)[:36])

    suspicious = compute_pi(circuit(L=0.5))
    check("L=0.5 H 给出单位量级警告",
          any("偏大" in w for w in suspicious.warnings),
          str([w[:18] for w in suspicious.warnings]))

    fast = compute_pi(circuit(), fc_i_hz=3000.0, fc_v_hz=100.0)
    check("fc_i=3 kHz > fsw/10 → critical 失败", not fast.critical_ok(),
          "；".join(c["name"] for c in fast.failed()))

    bad_ratio = compute_pi(circuit(), fc_i_hz=1000.0, fc_v_hz=500.0)
    check("fc_v=500 Hz > fc_i/5 → critical 失败", not bad_ratio.critical_ok(),
          "；".join(c["name"] for c in bad_ratio.failed()))

    try:
        compute_pi(circuit(), fc_i_hz=0.0, fc_v_hz=100.0)
        check("fc_i=0 → 抛 PIFormulaError", False)

    except PIFormulaError:
        check("fc_i=0 → 抛 PIFormulaError", True)

    cli_ok = pi_calculator.main(["--L", "220e-6", "--C", "470e-6", "--R", "30",
                                 "--vin", "21.55", "--vout", "60", "--json"])
    check("CLI 正常参数返回 0", cli_ok == 0, str(cli_ok))

    cli_bad = pi_calculator.main(["--L", "0", "--C", "470e-6", "--R", "30",
                                  "--vin", "21.55"])
    check("CLI 非法参数返回 2", cli_bad == 2, str(cli_bad))



def test_knowledge() -> None:
    print("\n[2] knowledge：控制知识固化与注入方式")

    ids = set(knowledge.ids())

    for required, label in (
        ("pi_basics", "PI 控制器基本原理"),
        ("cascade", "电压外环与电流内环级联"),
        ("crossover_gain", "穿越频率与 PI 参数关系"),
        ("inductor_effect", "电感/ESR 对控制器的影响"),
        ("capacitor_effect", "电容对控制器的影响"),
        ("load_effect", "负载与等效电阻的影响"),
        ("buck_vs_boost", "升降压模式下对象变化"),
        ("theory_vs_sim", "理论值与仿真最优的区别"),
        ("metrics_reading", "超调/振荡/响应/稳态误差判读"),
        ("saturation", "限幅与抗积分饱和"),
    ):
        check("知识条目存在：%s" % label, required in ids, required)

    block = knowledge.prompt_block(tags=knowledge.PRESETS["tuning"])
    check("tuning 预设可筛选出知识块", 200 < len(block) < 6000,
          "字符数=%d" % len(block))
    check("知识块不是超长 Prompt（<6000 字符）", len(block) < 6000,
          str(len(block)))

    hint = knowledge.diagnosis_hint("oscillation")
    check("按问题类型能定位到知识",
          "振荡" in hint or "瞬态" in hint, hint[:40])

    every = "".join(item["statement"] + item["implication"]
                    for item in knowledge.ENTRIES)
    check("知识库不硬编码本模型电路数值",
          all(token not in every
              for token in ("220", "470", "28.8", "0.0641")),
          "检查 220/470/28.8/0.0641")
    check("每条知识都有结论与影响",
          all(item.get("statement") and item.get("implication")
              and item.get("tags") for item in knowledge.ENTRIES),
          "共 %d 条" % len(knowledge.ENTRIES))


def test_goal_parser() -> None:
    print("\n[3] goal_parser：一句话目标 → 结构化目标")

    spec = parse_goal("请将当前双向DCDC的高压母线稳定在60V，自动完成双闭环PI整定")
    check("解析母线目标 60 V", near(spec.v_ref, 60.0), str(spec.v_ref))
    check("识别双闭环任务", spec.loop == "双闭环", str(spec.loop))
    check("识别拓扑提示（双向/DCDC）",
          "bidirectional" in spec.topology_hints
          and "dcdc" in spec.topology_hints, str(spec.topology_hints))
    check("未提到的指标不臆造",
          spec.overshoot_pct_max is None and spec.settle_max_s is None,
          spec.summary())

    spec2 = parse_goal("把母线稳定在48V，超调不超过3%，稳态误差0.5%，"
                       "调节时间20ms，启动电流不超过25A")
    check("解析 Vref=48 V", near(spec2.v_ref, 48.0), str(spec2.v_ref))
    check("解析超调 3%", near(spec2.overshoot_pct_max, 3.0),
          str(spec2.overshoot_pct_max))
    check("解析稳态误差 0.5%", near(spec2.ss_err_pct_max, 0.5),
          str(spec2.ss_err_pct_max))
    check("解析调节时间 20 ms → 0.02 s", near(spec2.settle_max_s, 0.02),
          str(spec2.settle_max_s))
    check("解析电流峰值 25 A", near(spec2.i_peak_max_a, 25.0),
          str(spec2.i_peak_max_a))

    empty = parse_goal("帮我看看这个模型")
    check("无电压数值时保持 None 并给出说明",
          empty.v_ref is None and bool(empty.notes), empty.summary())

    seconds = parse_goal("母线稳定在30V，调节时间0.5s")
    check("秒单位被正确换算", near(seconds.settle_max_s, 0.5),
          str(seconds.settle_max_s))


def _fake_summary(task_id: str = "unit_task") -> dict:
    params = {"voltage": {"kp": 0.3, "ki": 20.0, "kd": 0.0},
              "current": {"kp": 0.06, "ki": 5.8, "kd": 0.0}}

    return {
        "task_id": task_id,
        "started_at": "2026-01-01 10:00:00",
        "finished_at": "2026-01-01 10:05:00",
        "model_name": "双向DCDC_test",
        "model_file": "D:/PLECS4.7.5/projects/test.plecs",
        "initial_params": params,
        "initial_source": "理论初值",
        "theory": {
            "design_params": params,
            "crossover_hz": {"current": 1000.0, "voltage": 100.0},
            "plant": "vin",
            "drive_voltage_v": 21.5528,
            "critical_ok": True,
            "circuit": {
                "L_h": 220e-6, "r_ohm": 0.02, "C_f": 470e-6, "R_ohm": 30.0,
                "v_in_v": 21.5528, "v_out_v": 59.9697, "f_sw_hz": 20000.0,
                "topology": {"mode": "boost_ccm", "basis": "Vout>Vin"},
                "sources": {"L": "模型/L1 → L=0.00022"},
            },
        },
        "final_params": params,
        "final_objectives": {"settle_s": 0.03, "overshoot_pct": 1.2,
                             "ss_err_pct": 0.05, "i_peak_a": 12.0},
        "final_metrics": {"V_tail_mean": 60.01, "V_tail_error_pct": 0.02,
                          "i_abs_max": 12.0, "V_ripple_20k_mean": 0.02,
                          "oscillation": {"oscillating": False}},
        "final_checks": {"voltage": True, "overshoot": True, "ss_error": True,
                         "no_oscillation": True, "current": True,
                         "low_side": True},
        "rounds": [
            {"round_index": 0, "kind": "theory", "params_after": params,
             "timestamp": "2026-01-01 10:00:10"},
            {"round_index": 1, "kind": "candidate", "params_after": params,
             "timestamp": "2026-01-01 10:01:00", "feasible": True,
             "objectives": {"settle_s": 0.03}, "decision_source": "agent",
             "agent_analysis": "超调偏大", "agent_strategy": "电压环 Ki×0.5"},
        ],
        "verdict": "通过：全部控制目标满足",
        "stop_reason": "第 2 轮候选已满足全部控制目标",
        "candidate_sims": 2,
    }


def test_memory() -> None:
    print("\n[4] memory：实验记忆持久化与重读")

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "experiment_memory.jsonl"

        first = ExperimentMemory(path)
        check("新建记忆文件前为空", first.load() == [] and not path.is_file())

        first.remember(_fake_summary("unit_task"), task_dir=tmp)
        check("落盘后文件存在", path.is_file(), str(path))

        # 模拟「关掉程序再重启」：新实例只按路径读取
        restarted = ExperimentMemory(path)
        entries = restarted.load()
        check("重启后能读到历史实验", len(entries) == 1, "条数=%d" % len(entries))

        entry = entries[0]
        check("记忆里有模型名与拓扑",
              entry["model_name"] == "双向DCDC_test"
              and entry["topology"]["mode"] == "boost_ccm",
              "%s / %s" % (entry["model_name"], entry["topology"]["mode"]))
        check("记忆里有电路参数与来源",
              near(entry["circuit"]["L_h"], 220e-6)
              and entry["circuit"]["sources"]["L"].startswith("模型/L1"),
              str(entry["circuit"]["sources"].get("L")))
        check("记忆里有理论参数与实际 PI 参数",
              entry["theory"]["params"]["current"]["kp"] == 0.06
              and entry["final_params"]["voltage"]["kp"] == 0.3,
              "theory=%s final=%s"
              % (entry["theory"]["params"]["current"],
                 entry["final_params"]["voltage"]))
        check("记忆里有每轮 Agent 理由",
              any(r.get("agent_strategy") == "电压环 Ki×0.5"
                  for r in entry["rounds"]), "共 %d 轮" % len(entry["rounds"]))
        check("记忆里有成功标记与结论",
              entry["success"] is True and "通过" in entry["verdict"],
              str(entry["verdict"]))

        # 同一任务重复写入：应覆盖而不是新增
        summary = _fake_summary("unit_task")
        summary["verdict"] = "未完全达标：稳态误差 1.4% > 1.0%"
        summary["final_checks"] = {"voltage": False, "overshoot": True}
        restarted.remember(summary)
        again = ExperimentMemory(path).load()
        check("同 task_id 覆盖而非重复", len(again) == 1, "条数=%d" % len(again))
        check("覆盖后 success 随之更新", again[0]["success"] is False,
              str(again[0]["success"]))

        # 损坏行不影响读取
        with path.open("a", encoding="utf-8") as handle:
            handle.write("{这不是合法 JSON\n")

        check("损坏行被跳过", len(ExperimentMemory(path).load()) == 1)

        memory = ExperimentMemory(path)
        context = memory.prior_context("双向DCDC_test")
        check("给 LLM 的记忆上下文可用",
              context["available"] and context["entries"][0]["agent_reasons"],
              str(context["entries"][0]["agent_reasons"]))
        check("记忆上下文不含硬编码参数照抄建议",
              "不能直接照抄" in context["note"], context["note"][:24])
        check("记忆表格可读", any("成功" in line or "未达标" in line
                                  for line in memory.render_table()), "ok")

        other = memory.prior_context("别的模型")
        check("别的模型没有记忆时明确说明", not other["available"],
              other["note"][:20])


def test_integration() -> None:
    print("\n[5] 集成约定：Prompt 只引用模块、安全门不误判启动瞬态")

    prompt = engine_module.SYSTEM_PROMPT
    check("Prompt 指向知识模块与计算模块",
          "agent/optimizer/knowledge.py" in prompt
          and "agent/optimizer/pi_calculator.py" in prompt,
          "含模块路径")
    check("Prompt 不内嵌公式本体",
          "2*pi" not in prompt and "2π·fc" not in prompt,
          "长度=%d" % len(prompt))
    check("Prompt 不硬编码母线电压",
          "参考 60 V" not in prompt, "已改为 context.goals.v_ref")

    settings = engine_module.TunerSettings(
        project_root=ROOT, model_name="m", model_file="m.plecs",
        ctrl_voltage="m/c1", ctrl_current="m/c2",
        runs_dir=ROOT / "results" / "runs", base_dir=ROOT / "results" / "x")

    check("TunerSettings 提供 plant/memory/goal 字段",
          settings.plant == "vin" and settings.memory_path is None
          and settings.goal_text == "", settings.plant)

    # 兼容层：agent.tuning.theory.compute_design 与新模块结果一致
    legacy = LegacyCircuit(L=MODEL["L"], r=MODEL["r"], C=MODEL["C"],
                           R=MODEL["R"], f_sw=MODEL["fsw"],
                           v_in=MODEL["vin"], v_out=MODEL["vout"])
    legacy_design = compute_design(legacy, 1000.0, 100.0)
    new_design = compute_pi(circuit(), fc_i_hz=1000.0, fc_v_hz=100.0)

    check("兼容层与 pi_calculator 结果一致",
          all(near(a, b, 1e-9) for a, b in
              zip(legacy_design.params().as_vector(),
                  new_design.params().as_vector())),
          legacy_design.params().describe())

    # 安全门：短仿真窗口内的启动瞬态不再被误判为振荡
    class _Stub:
        class s:                                     # noqa: N801
            goals = engine_module.Goals(v_ref=60.0, band=0.02)

    gate = engine_module.AutoTuner._safety_gate

    transient_metrics = {
        "i_abs_max": 20.0,
        "V_tail_mean": 53.91,
        "oscillation": {"oscillating": True, "v_lp_pp": 3.68,
                        "i_lp_pp": 3.34, "v_sign_flips": 0},
    }
    passed, reasons, notes = gate(_Stub(), transient_metrics,
                                  {"aborts": []})
    check("启动瞬态不被判为振荡（不中止）", passed and notes and not reasons,
          (notes[0][:40] if notes else "-"))

    steady_metrics = {
        "i_abs_max": 20.0,
        "V_tail_mean": 60.0,
        "oscillation": {"oscillating": True, "v_lp_pp": 3.68,
                        "i_lp_pp": 3.34, "v_sign_flips": 7},
    }
    passed2, reasons2, _ = gate(_Stub(), steady_metrics, {"aborts": []})
    check("目标带内的持续振荡仍然判异常", not passed2 and bool(reasons2),
          reasons2[0][:40] if reasons2 else "-")

    over_metrics = {
        "i_abs_max": 80.0,
        "V_tail_mean": 53.0,
        "oscillation": {"oscillating": False},
    }
    passed3, reasons3, _ = gate(_Stub(), over_metrics, {"aborts": []})
    check("异常电流仍然立即中止", not passed3, reasons3[0][:30])


def main() -> int:
    test_pi_calculator()
    test_knowledge()
    test_goal_parser()
    test_memory()
    test_integration()

    print("\n" + "=" * 72)
    print("结果：PASS=%d FAIL=%d" % (PASS, FAIL))
    print("=" * 72)

    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:                                       # noqa: BLE001
            pass

    raise SystemExit(main())
