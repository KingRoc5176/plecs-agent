"""V3.4 阶段：电流内环调参的单轮指标提取与台账（只读波形）。

复用 v33p2_metrics.analyse()（低通/纹波分离算法一致），
额外补充“启动阶段最大绝对电流”，台账独立为 v34_ledger.json。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from v33p2_metrics import analyse, ORDER  # noqa: E402

RUNS = r"D:\PLECS\PLECS_AGENT\results\runs"
OUT = r"D:\PLECS\PLECS_AGENT\results\baseline"
LEDGER = os.path.join(OUT, "v34_ledger.json")


def startup_max_abs_i(run, window=0.2):
    best = 0.0
    t = run["time"]
    i = run["values"][0]

    for a, b in zip(t, i):
        if a > window:
            break
        if abs(b) > best:
            best = abs(b)

    return best


def main():
    run_id, label = sys.argv[1], sys.argv[2]
    ikp = sys.argv[3] if len(sys.argv) > 3 else None
    iki = sys.argv[4] if len(sys.argv) > 4 else None

    with open(os.path.join(RUNS, run_id + ".json"), encoding="utf-8") as fh:
        run = json.load(fh)

    m = analyse(run)
    m["i_startup_max_abs_0_200ms"] = startup_max_abs_i(run)

    print("run_id = %s  label = %s  电流环 Kp = %s  Ki = %s" %
          (run_id, label, ikp, iki))
    print("  点数 %d  区间 %.6f~%.6f s  通道 %d"
          % (m["samples"], run["time"][0], m["t_end_s"], len(run["values"])))

    for title, key, unit in ORDER:
        val = m[key]
        txt = "None" if val is None else (
            "%.9f" % val if unit in ("s", "V/s") else "%.6f" % val)
        print("  %-26s %-16s %s" % (title, txt, unit))
    print("  %-26s %-16s %s" %
          ("启动最大绝对电流(0-200ms)",
           "%.6f" % m["i_startup_max_abs_0_200ms"], "A"))

    os.makedirs(OUT, exist_ok=True)

    with open(os.path.join(OUT, "v34_%s.json" % label), "w",
              encoding="utf-8") as fh:
        json.dump({"label": label, "run_id": run_id, "i_kp": ikp,
                   "i_ki": iki, "metrics": m}, fh,
                  ensure_ascii=False, indent=2)

    ledger = {"rounds": []}

    if os.path.exists(LEDGER):
        with open(LEDGER, encoding="utf-8") as fh:
            ledger = json.load(fh)

    ledger["rounds"] = [r for r in ledger["rounds"] if r["label"] != label]
    ledger["rounds"].append({"label": label, "run_id": run_id,
                             "i_kp": ikp, "i_ki": iki, "metrics": m})

    with open(LEDGER, "w", encoding="utf-8") as fh:
        json.dump(ledger, fh, ensure_ascii=False, indent=2)

    print("单轮指标 ->", os.path.join(OUT, "v34_%s.json" % label))
    print("台账     ->", LEDGER, "（共 %d 轮）" % len(ledger["rounds"]))


if __name__ == "__main__":
    main()
