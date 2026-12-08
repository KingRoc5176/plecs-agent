"""V4.0 自主整定：不连接 PLECS 的逻辑测试（第五步）。

覆盖：
1. 指标算法与 V3.3 已验证实现（agent/logs/v33p2_metrics.py）逐项对齐；
2. 振荡判据：正常衰减不误判，持续低频振荡能识别；
3. 参数约束：非法值拒绝、边界检查、裁剪、重复实验拦截；
4. 数值辅助：样本足够时给出边界内、未试过的建议；
5. 评价与排序：可行解优先，其次调节时间/电流/纹波；
6. 台账：round/summary 落盘、ledger 追加不覆盖旧任务；
7. LLM JSON 解析（代码块、前后缀噪声）。

运行：
    python test/v40_tuning_logic_test.py
"""

from __future__ import annotations

import json
import math
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "agent" / "logs"))

from agent.tuning.advisor import NumericAdvisor                     # noqa: E402
from agent.tuning.engine import _extract_json                       # noqa: E402
from agent.tuning.metrics import (Goals, analyse, evaluate,          # noqa: E402
                                  is_better)
from agent.tuning.params import (GuardError, ParamSet,               # noqa: E402
                                 bound_violations, clamp_to_bounds,
                                 diff_text, is_duplicate, parse_params)
from agent.tuning.records import TaskStore, render_markdown          # noqa: E402
from agent.tuning.theory import (Circuit, TheoryError, compute_design,  # noqa: E402
                                design_from_numbers, read_operating_point,
                                render_circuit, render_design)

RUNS = ROOT / "results" / "runs"
REFERENCE_RUN = "run_20261105_183914_ce53e1"

PASS = 0
FAIL = 0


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


def synthetic_run(steady_v: float = 60.0, ripple: float = 2.0,
                  osc_hz: float = 0.0, osc_amp: float = 0.0,
                  fsw: float = 20000.0, dur: float = 0.2,
                  i_steady: float = -5.7) -> dict:
    """生成可控的合成 run：含 20 kHz 纹波，可选低频振荡。"""

    n = int(dur * fsw * 40)
    dt = dur / (n - 1)
    t, v, i = [], [], []

    for k in range(n):
        tk = k * dt
        base = steady_v if tk > 0.02 else steady_v * (tk / 0.02)
        low = osc_amp * math.sin(2 * math.pi * osc_hz * tk) if osc_hz else 0.0
        sw = 0.5 * ripple * math.sin(2 * math.pi * fsw * tk)
        t.append(tk)
        v.append(base + low + sw)
        i.append(i_steady + low * 0.1 + 0.5 * sw)

    return {"time": t, "values": [i, v, [20.0] * n]}



def test_metrics_parity() -> None:
    print("\n[1] 指标算法与 V3.3 实现对齐（真实历史 run）")
    path = RUNS / (REFERENCE_RUN + ".json")

    if not path.is_file():
        check("历史 run 存在", False, str(path))
        return

    with path.open(encoding="utf-8") as handle:
        run = json.load(handle)

    import v33p2_metrics as legacy

    old = legacy.analyse(run)
    new = analyse(run, Goals())

    pairs = [
        ("V_overshoot_filt_pct", "V_overshoot_filt_pct"),
        ("V_band_settle_filt_s", "V_band_settle_filt_s"),
        ("V_band_first_entry_filt_s", "V_band_first_entry_filt_s"),
        ("V_ripple_20k_mean", "V_ripple_20k_mean"),
        ("i_ripple_20k_mean", "i_ripple_20k_mean"),
        ("V_last100ms_filt_pp", "V_tail_filt_pp"),
        ("i_last100ms_filt_pp", "i_tail_filt_pp"),
        ("V_last2ms_pp", "V_last2ms_pp"),
        ("i_last2ms_pp", "i_last2ms_pp"),
        ("V_last100ms_mean", "V_tail_mean"),
        ("i_last100ms_mean", "i_tail_mean"),
        ("V_last100ms_rms", "V_tail_rms"),
        ("i_last100ms_rms", "i_tail_rms"),
    ]

    for legacy_key, new_key in pairs:
        check("对齐 %-26s" % legacy_key,
              near(new.get(new_key), old.get(legacy_key)),
              "legacy=%r new=%r" % (old.get(legacy_key), new.get(new_key)))

    i_abs = max(abs(old["i_full_max_raw"]), abs(old["i_full_min_raw"]))
    check("i_abs_max 与历史口径一致", near(new["i_abs_max"], i_abs),
          "new=%.6f legacy=%.6f" % (new["i_abs_max"], i_abs))

    check("低压侧 ch2 已统计",
          isinstance(new.get("ch2"), dict)
          and new["ch2"]["tail_mean"] is not None,
          "ch2.tail_mean=%r" % (new.get("ch2") or {}).get("tail_mean"))

    check("正常波形不判振荡", not new["oscillation"]["oscillating"],
          str(new["oscillation"]))


def test_oscillation() -> None:
    print("\n[2] 振荡判据")

    clean = analyse(synthetic_run(), Goals())
    check("阶跃+纹波不误判", not clean["oscillation"]["oscillating"],
          "V_pp=%s" % clean["oscillation"]["v_lp_pp"])

    bad = analyse(synthetic_run(osc_hz=120.0, osc_amp=1.5), Goals())
    check("120Hz 振荡被识别", bad["oscillation"]["oscillating"],
          "V_pp=%s flips=%s" % (bad["oscillation"]["v_lp_pp"],
                                bad["oscillation"]["v_sign_flips"]))

    ev_clean = evaluate(clean, Goals(), expected_end_s=0.2)
    check("干净波形无振荡违规",
          not any("振荡" in v for v in ev_clean["violations"]),
          str(ev_clean["violations"]))


def test_params() -> None:
    print("\n[3] 参数约束")

    ok = parse_params({"voltage": {"kp": 0.5, "ki": 20.0},
                       "current": {"kp": 0.05, "ki": 40.0}})
    check("合法参数解析", ok.key() == (0.5, 20.0, 0.05, 40.0), ok.describe())

    for bad, label in (
        ({"voltage": {"kp": 0, "ki": 1}, "current": {"kp": 1, "ki": 1}}, "零值"),
        ({"voltage": {"kp": -1, "ki": 1}, "current": {"kp": 1, "ki": 1}}, "负值"),
        ({"voltage": {"kp": 1, "ki": 1}, "current": {"kp": 1, "ki": 1e9}},
         "超绝对上限"),
        ({"voltage": {"kp": 1}}, "缺字段"),
    ):
        try:
            parse_params(bad)
            check("拒绝 %s" % label, False)

        except GuardError as exc:
            check("拒绝 %s" % label, True, str(exc)[:60])

    ref = ParamSet(1.0, 1.0, 1.0, 1.0)
    issues = bound_violations(ParamSet(10.0, 1.0, 1.0, 1.0), ref)
    check("10 倍越界被拦下", len(issues) == 1, str(issues))

    clipped, notes = clamp_to_bounds(ParamSet(10.0, 0.01, 1.0, 1.0), ref)
    check("越界裁剪到边界",
          clipped.v_kp == 5.0 and clipped.v_ki == 0.1, str(notes))

    check("重复检测",
          is_duplicate(ref, [ref])
          and not is_duplicate(ParamSet(1.0, 1.0, 1.0, 2.0), [ref]))

    probe = diff_text(ParamSet(2.0, 1.0, 1.0, 1.0), ref)
    check("参数变化文本", "电压Kp ×2" in probe, probe)



def test_evaluation() -> None:
    print("\n[4] 评价与排序")

    good = evaluate(analyse(synthetic_run(), Goals()), Goals(),
                    expected_end_s=0.2)
    check("干净波形可行", good["feasible"], str(good["violations"]))
    check("可行排序键以 0 开头", good["rank_key"][0] == 0, str(good["rank_key"]))

    over = evaluate(analyse(synthetic_run(steady_v=63.0), Goals()), Goals(),
                    expected_end_s=0.2)
    check("稳态误差 5% 判不可行",
          not over["feasible"]
          and any("稳态误差" in v for v in over["violations"]),
          str(over["violations"]))

    hot = evaluate(analyse(synthetic_run(i_steady=-80.0), Goals()), Goals(),
                   expected_end_s=0.2)
    check("异常电流判不可行",
          not hot["feasible"]
          and any("异常电流" in v for v in hot["violations"]),
          str(hot["violations"]))

    check("可行解优于不可行解", good["rank_key"] < hot["rank_key"],
          "%s < %s" % (good["rank_key"], hot["rank_key"]))
    check("is_better 比较", is_better((0, 1, 1, 1), (0, 2, 9, 9))
          and not is_better((1, 0, 0, 0), (0, 9, 9, 9)))


def test_advisor() -> None:
    print("\n[5] 数值辅助建议")

    advisor = NumericAdvisor()

    for kp_v, ki_v, settle in ((1.0, 1.0, 900.0), (0.5, 2.0, 600.0),
                               (0.25, 4.0, 300.0), (0.125, 8.0, 150.0)):
        evaluation = {
            "feasible": True,
            "violations": [],
            "aborts": [],
            "objectives": {"settle_s": settle / 1000.0, "i_peak_a": 25.0,
                           "v_ripple_20k": 2.0},
        }
        advisor.add(ParamSet(kp_v, ki_v, 0.05, 40.0), evaluation)

    hint = advisor.suggest(ParamSet(0.25, 4.0, 0.05, 40.0))
    check("样本足够时给出建议", hint is not None)

    if hint is None:
        return

    target = hint["params"]
    ref = ParamSet(0.25, 4.0, 0.05, 40.0)
    check("建议落在边界内", not bound_violations(target, ref),
          target.describe())
    check("建议不与参考点重复", not is_duplicate(target, [ref]),
          target.describe())
    print("       建议：%s（R²=%.4f）" % (hint["text"], hint["r2"]))

    empty = NumericAdvisor()
    check("样本不足时不给建议", empty.suggest(ref) is None)


def test_records() -> None:
    print("\n[6] 台账落盘")

    with tempfile.TemporaryDirectory() as tmp:
        store = TaskStore(Path(tmp), "v40_selftest")

        record = {
            "round_index": 0, "kind": "baseline", "params_before": {},
            "params_after": {}, "run_id": "run_x", "feasible": False,
            "note": "selftest",
        }
        path = store.save_round(record)
        check("round 落盘", path.is_file(), path.name)
        check("round 可回读", len(store.load_rounds()) == 1)
        check("round 不覆盖：不同序号独立文件",
              store.round_path(1) != store.round_path(0))

        summary = {
            "task_id": "v40_selftest", "model_name": "m", "verdict": "测试",
            "stop_reason": "selftest", "started_at": "t0", "finished_at": "t1",
            "initial_params_text": "a", "final_params_text": "b",
            "goals": {}, "final_metrics": {}, "final_objectives": {},
            "final_checks": {}, "rounds": [], "conclusions": ["c"],
        }
        json_path, md_path = store.save_summary(summary)
        check("summary.json 落盘", json_path.is_file())
        check("summary.md 落盘",
              md_path.is_file() and "V4.0" in md_path.read_text("utf-8"))
        check("markdown 渲染可独立调用", render_markdown(summary).startswith("#"))

        store.append_ledger({"task_id": "v40_selftest", "verdict": "测试"})
        store.append_ledger({"task_id": "v40_selftest", "verdict": "测试2"})
        ledger = json.loads(store.ledger_path.read_text("utf-8"))
        check("ledger 同任务不重复", len(ledger["tasks"]) == 1,
              str(ledger))

        other = TaskStore(Path(tmp), "v40_other")
        other.append_ledger({"task_id": "v40_other"})
        ledger = json.loads(store.ledger_path.read_text("utf-8"))
        check("ledger 保留旧任务", len(ledger["tasks"]) == 2, str(len(ledger["tasks"])))


def test_json_extract() -> None:
    print("\n[7] LLM 输出解析")

    payload = {"voltage": {"kp": 1.5, "ki": 3.0}, "stop": False}

    cases = [
        json.dumps(payload),
        "```json\n%s\n```" % json.dumps(payload),
        "好的，我的分析如下：%s 以上。" % json.dumps(payload),
    ]

    for index, text in enumerate(cases, 1):
        check("解析场景 %d" % index, _extract_json(text) == payload)

    check("非 JSON 返回 None", _extract_json("这不是 JSON") is None)
    check("空串返回 None", _extract_json("") is None)


def test_theory_design() -> None:
    print("\n[8] 理论 PI 计算（公式 / 适用条件 / 来源）")

    design = design_from_numbers(
        L=220e-6, r=0.02, C=470e-6, R=28.8, v_in=21.5528, f_sw=20e3,
        fc_i=1000.0, fc_v=100.0, v_out=59.9697, i_l_measured=-5.7915)

    check("电流环 Kp = 2πfc·L/Vin",
          near(design.kp_i, 2 * math.pi * 1000 * 220e-6 / 21.5528, 1e-5),
          str(design.kp_i))
    check("电流环 Ki = Kp·r/L",
          near(design.ki_i, design.kp_i * 0.02 / 220e-6, 1e-5), str(design.ki_i))
    check("电压环 Kp = 2πfc·C",
          near(design.kp_v, 2 * math.pi * 100 * 470e-6, 1e-5), str(design.kp_v))
    check("电压环 Ki = Kp/(R·C)",
          near(design.ki_v, design.kp_v / (28.8 * 470e-6), 1e-5), str(design.ki_v))
    check("fc 是可配置参数（改 fc 就改结果）",
          not near(design_from_numbers(
              L=220e-6, r=0.02, C=470e-6, R=28.8, v_in=21.5528, f_sw=20e3,
              fc_i=2000.0, fc_v=200.0).kp_i, design.kp_i))
    check("适用条件全部通过（critical）", design.critical_ok(),
          "；".join(c["name"] for c in design.failed()))
    check("导出量含占空比与 RHP 零点",
          near(design.derived["duty_estimate"], 1 - 21.5528 / 59.9697, 1e-4)
          and design.derived["boost_rhp_zero_hz"] > 0,
          str(design.derived["boost_rhp_zero_hz"]))
    check("理论值写入 ParamSet 的顺序：v_kp,v_ki,i_kp,i_ki",
          design.params().as_vector() == [design.kp_v, design.ki_v,
                                          design.kp_i, design.ki_i])

    bad = design_from_numbers(
        L=220e-6, r=0.02, C=470e-6, R=28.8, v_in=21.5528, f_sw=20e3,
        fc_i=5000.0, fc_v=2000.0, v_out=59.9697)
    check("fc_i > fsw/10 时判不满足并阻止写入", not bad.critical_ok(),
          str([c["name"] for c in bad.failed()]))

    try:
        design_from_numbers(L=0.0, r=0.02, C=470e-6, R=28.8, v_in=21.5,
                            f_sw=20e3, fc_i=1000.0, fc_v=100.0)
        check("L≤0 抛 TheoryError", False)

    except TheoryError:
        check("L≤0 抛 TheoryError", True)

    # 运行点与负载交叉校验（用参考 run 的真实波形）
    op = read_operating_point(RUNS, REFERENCE_RUN, tail=500)

    if op is None:
        check("能读取真实仿真工作点", False, "缺少参考 run")

    else:
        check("能读取真实仿真工作点", op.v_out > 50 and op.v_in > 10,
              "Vin=%.3f V，Vout=%.3f V，iL=%.3f A"
              % (op.v_in, op.v_out, op.i_l))
        check("负载等效电阻与 R4=30 Ω 同量级",
              op.r_equivalent is not None
              and 0.7 * 30 <= op.r_equivalent <= 1.3 * 30,
              str(op.r_equivalent))

    circuit = Circuit(L=220e-6, r=0.02, C=470e-6, R=28.8, f_sw=20e3,
                      v_in=21.5528, v_out=59.9697, op=op,
                      sources={"L": "test"}, extras={"cap_input": 470e-6},
                      warnings=["测试告警"])

    derived_circuit = compute_design(circuit, 1000.0, 100.0)
    check("compute_design 与纯函数结果一致",
          all(near(a, b, 1e-5) for a, b in
              zip(derived_circuit.params().as_vector(),
                  design.params().as_vector())),
          derived_circuit.params().describe())
    check("电路参数来源被带进报告",
          any("来源" in line for line in render_circuit(circuit)))
    check("告警一并进入报告",
          any("测试告警" in line for line in
              render_design(derived_circuit)))


def main() -> int:
    print("=" * 72)
    print("V4.0 自动整定逻辑测试（不连接 PLECS）")
    print("=" * 72)

    test_metrics_parity()
    test_oscillation()
    test_params()
    test_evaluation()
    test_advisor()
    test_records()
    test_json_extract()
    test_theory_design()

    print("\n" + "=" * 72)
    print("结果：PASS=%d FAIL=%d" % (PASS, FAIL))
    print("=" * 72)

    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
