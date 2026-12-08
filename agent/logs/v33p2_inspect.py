"""V3.3 第二阶段：启动瞬态细节对比（低通序列，只读波形）。"""
import json
import sys
from bisect import bisect_left

RUNS = r"D:\PLECS\PLECS_AGENT\results\runs"
TP = 1.0 / 20000.0
PROBES = (0.001, 0.002, 0.005, 0.01, 0.02, 0.03, 0.05, 0.08, 0.1)


def interp(t, ts, ys):
    if t <= ts[0]:
        return ys[0]
    if t >= ts[-1]:
        return ys[-1]
    j = bisect_left(ts, t)
    t0, t1, y0, y1 = ts[j - 1], ts[j], ys[j - 1], ys[j]

    return y0 if t1 == t0 else y0 + (y1 - y0) * (t - t0) / (t1 - t0)


def cumtrapz(t, y):
    f = [0.0] * len(t)

    for i in range(1, len(t)):
        f[i] = f[i - 1] + (y[i] + y[i - 1]) * 0.5 * (t[i] - t[i - 1])

    return f


def lowpass(t, y, f):
    tc, yc = [], []
    k = 0

    while (k + 1) * TP <= t[-1]:
        a, b = k * TP, (k + 1) * TP
        tc.append(0.5 * (a + b))
        yc.append((interp(b, t, f) - interp(a, t, f)) / TP)
        k += 1

    return tc, yc


def load(run_id):
    with open(RUNS + "\\" + run_id + ".json", encoding="utf-8") as fh:
        run = json.load(fh)

    t = run["time"]
    v = run["values"][1]
    i = run["values"][0]
    tcv, vc = lowpass(t, v, cumtrapz(t, v))
    tci, ic = lowpass(t, i, cumtrapz(t, i))

    return run_id, t, v, i, tcv, vc, tci, ic


def report(run_id):
    _, t, v, i, tcv, vc, tci, ic = load(run_id)
    j = min(range(len(ic)), key=lambda k: ic[k])

    print("== %s ==" % run_id)
    print("  i_L 低通最小值 %.4f A @ %.4f ms（此时 V=%.3f V）"
          % (ic[j], tci[j] * 1e3, interp(tci[j], tcv, vc)))
    k2 = min(range(len(tci)), key=lambda k: tci[k] <= 0.05 and True)
    imin50 = min(ic[:len([x for x in tci if x <= 0.05])])
    print("  前 50 ms 内 i_L 低通最小值 %.4f A" % imin50)
    print("  t(ms)   V_filt(V)  i_filt(A)   i_raw_min(A)")
    for p in PROBES:
        seg = [(a, b) for a, b in zip(t, i) if abs(a - p) < 0.0004]
        raw_min = min(b for _, b in seg) if seg else float("nan")
        print("  %6.2f  %9.4f  %9.4f  %11.4f"
              % (p * 1e3, interp(p, tcv, vc), interp(p, tci, ic), raw_min))

    # 50 ms 之后是否还有低频摆动（振荡判据）
    tail_t = [a for a in tcv if a >= 0.05]
    tail_v = [b for a, b in zip(tcv, vc) if a >= 0.05]
    over = sum(1 for b in tail_v if b > 60.0)
    below = sum(1 for b in tail_v if b < 59.8)
    print("  50 ms 后低通电压：max %.4f / min %.4f，>60V 点数 %d，<59.8V 点数 %d"
          % (max(tail_v), min(tail_v), over, below))
    print()


for rid in sys.argv[1:]:
    report(rid)
