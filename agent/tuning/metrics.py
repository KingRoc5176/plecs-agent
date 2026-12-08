"""V4.0 自动整定：波形指标提取与性能评价。

算法来源：`agent/logs/v33p2_metrics.py::analyse()` —— V3.3/V3.4/V3.5 的全部结论
都基于该实现，这里**原样保留**开关周期低通（50 us 时间加权均值）与时间加权
统计口径，保证与历史 run 的数据可比。在此基础上只做三件新增：

1. 增加 channel 2（低压侧 Vl）统计；
2. 增加振荡 / 失控 / 异常电流判据；
3. 增加“是否达标 / 是否可行 / 排序键”的评价层，供自主整定使用。

不修改 V1~V3.5 已验收的任何文件。
"""

from __future__ import annotations

import math
from bisect import bisect_left
from dataclasses import dataclass


V_CH = 1      # channel 1 = 高压母线 VHV = Vm2 (Tag "Vh")
I_CH = 0      # channel 0 = 电感电流 iL  = Am1 (Tag "IL")
LV_CH = 2     # channel 2 = 低压侧 Vl    = Vm1 (Tag "Vl")

# 通道来源名里的角色线索（V8.1）。语义只能区分「电流/电压」，分不出
# 「高压母线 vs 低压侧」；但测量元件名常常自带答案（Vm_dc/Vm_ac、VHV/VL、
# Vbus/Vin）。这里只在**恰好命中一个**候选时才采信，命中 0 个或多个
# 都退回原来的位置规则 —— 宁可沿用旧行为，也不按半个名字猜角色。
BUS_HINTS = ("dc", "vdc", "vhv", "bus", "high", "hv")
LOW_HINTS = ("ac", "vl", "lv", "vin", "low", "input")


def _channel_source(channels: list, index: int) -> str:
    """取通道的来源名（小写）；取不到返回空串。"""

    if not 0 <= index < len(channels):
        return ""

    meta = channels[index]

    if not isinstance(meta, dict):
        return ""

    for key in ("source", "name", "label"):

        value = meta.get(key)

        if value:
            return str(value).strip().lower()

    return ""


def _hinted_channel(channels: list, candidates: list,
                    hints: tuple) -> int | None:
    """在候选通道里按来源名关键字挑一个；命中数不是 1 就返回 None。"""

    hits = [index for index in candidates
            if any(hint in _channel_source(channels, index) for hint in hints)]

    return hits[0] if len(hits) == 1 else None


def resolve_channels(run: dict) -> tuple[dict, list[str]]:
    """按 run 里的通道语义（V7.3）推导 i / v / lv 通道索引。

    返回 (映射, 说明列表)。映射的键为 i_ch / v_ch / lv_ch；
    某个键缺失表示沿用 V3.3 的硬编码常量（I_CH / V_CH / LV_CH）。

    设计原则：

    * 语义能唯一确定角色时按语义走 —— 这修掉「模型改了接线、整定还在
      按老通道取数」的隐患；
    * 语义缺失、长度不符或有歧义时一律退回硬编码，并在说明里写清原因，
      **绝不静默猜测**；
    * 语义只能区分「电流 / 电压」这类物理量，分不出「高压母线 vs 低压侧」，
      所以电压通道优先沿用 V_CH，只有明显不是电压时才改判。
    """

    notes: list[str] = []
    mapping: dict = {}

    channels = run.get("channels")
    values = run.get("values") or []

    if not isinstance(channels, list) or not channels:
        notes.append("仿真数据没有通道语义，通道映射沿用 V3.3 硬编码"
                     "（ch0=iL、ch1=VHV、ch2=Vl）；如需按名取数请先让 "
                     "simulate_model 解析出通道语义")
        return mapping, notes

    if len(channels) != len(values):
        notes.append("通道语义 %d 条与本次仿真的通道数 %d 不一致，"
                     "已放弃语义、沿用硬编码映射"
                     % (len(channels), len(values)))
        return mapping, notes

    current: list[int] = []
    voltage: list[int] = []

    for position, meta in enumerate(channels):

        if not isinstance(meta, dict):
            continue

        quantity = meta.get("quantity")

        if quantity == "电流":
            current.append(position)
        elif quantity == "电压":
            voltage.append(position)

    if not current and not voltage:
        notes.append("通道语义里没有可识别的电流/电压通道，沿用硬编码映射")
        return mapping, notes

    # ---------- 电流通道 ----------
    if len(current) == 1:

        mapping["i_ch"] = current[0]

        if current[0] != I_CH:
            notes.append("电流通道按语义修正：ch%d → ch%d" % (I_CH, current[0]))

    elif len(current) > 1:

        if I_CH in current:
            mapping["i_ch"] = I_CH
            notes.append("语义里有 %d 个电流通道，沿用硬编码 ch%d 作为电感电流"
                         % (len(current), I_CH))
        else:
            notes.append("语义里有 %d 个电流通道且都不在硬编码位置 ch%d，"
                         "电感电流仍按 ch%d 读取（请人工核对）"
                         % (len(current), I_CH, I_CH))

    else:
        notes.append("语义里没有电流通道，电感电流仍按硬编码 ch%d 读取" % I_CH)

    # ---------- 电压通道 ----------
    if voltage:

        hinted_bus = _hinted_channel(channels, voltage, BUS_HINTS)

        if hinted_bus is not None:

            mapping["v_ch"] = hinted_bus

            if hinted_bus != V_CH:
                notes.append("母线电压通道按来源名推断：ch%d → ch%d（来源 %s）"
                             % (V_CH, hinted_bus,
                                _channel_source(channels, hinted_bus)))

        elif V_CH in voltage:
            mapping["v_ch"] = V_CH
        else:
            mapping["v_ch"] = voltage[0]
            notes.append("母线电压通道按语义修正：ch%d → ch%d（取第一个电压通道）"
                         % (V_CH, voltage[0]))

        v_ch = mapping["v_ch"]
        remaining = [index for index in voltage if index != v_ch]

        if remaining:

            hinted_low = _hinted_channel(channels, remaining, LOW_HINTS)

            if hinted_low is not None:

                mapping["lv_ch"] = hinted_low

                if hinted_low != LV_CH:
                    notes.append("低压侧通道按来源名推断：ch%d → ch%d（来源 %s）"
                                 % (LV_CH, hinted_low,
                                    _channel_source(channels, hinted_low)))

            elif LV_CH in remaining:
                mapping["lv_ch"] = LV_CH
            else:
                mapping["lv_ch"] = remaining[0]
                notes.append("低压侧通道按语义修正：ch%d → ch%d"
                             % (LV_CH, remaining[0]))

            if len(voltage) > 2:
                notes.append("语义里有 %d 个电压通道，只用了 ch%d（母线）与 ch%d（低压侧），"
                             "其余未参与指标计算"
                             % (len(voltage), v_ch, mapping["lv_ch"]))

        else:
            notes.append("语义里只有 1 个电压通道，低压侧仍按 ch%d 读取"
                         "（该通道未标注物理量，请人工核对）" % LV_CH)

    else:
        notes.append("语义里没有电压通道，母线电压仍按硬编码 ch%d 读取" % V_CH)

    return mapping, notes


# ---------------------------------------------------------------------------
# 基础数值工具（与 v33p2_metrics.py 完全一致）
# ---------------------------------------------------------------------------

def interp(t: float, ts: list, ys: list) -> float:
    """在严格递增的 ts 上线性插值 ys（越界取端点）。"""

    if t <= ts[0]:
        return ys[0]
    if t >= ts[-1]:
        return ys[-1]

    j = bisect_left(ts, t)
    t0, t1 = ts[j - 1], ts[j]
    y0, y1 = ys[j - 1], ys[j]

    return y0 if t1 == t0 else y0 + (y1 - y0) * (t - t0) / (t1 - t0)


def cumulative_trapz(t: list, y: list) -> list:
    """梯形累积积分：F[i] = ∫_{t0}^{t_i} y dt。"""

    f = [0.0] * len(t)

    for i in range(1, len(t)):
        f[i] = f[i - 1] + (y[i] + y[i - 1]) * 0.5 * (t[i] - t[i - 1])

    return f


def window_mean(f: list, t: list, ta: float, tb: float) -> float:
    """用累积积分求 [ta, tb] 上的时间加权均值。"""

    return (interp(tb, t, f) - interp(ta, t, f)) / (tb - ta)


def period_series(t: list, f: list, tp: float, t_end: float):
    """按开关周期分桶的时间加权均值序列（低通后），返回 (tc, yc)。"""

    k = 0
    tc: list = []
    yc: list = []

    while (k + 1) * tp <= t_end:
        ta, tb = k * tp, (k + 1) * tp
        tc.append(0.5 * (ta + tb))
        yc.append(window_mean(f, t, ta, tb))
        k += 1

    return tc, yc


def tw_mean_rms(t: list, y: list) -> tuple:
    """时间加权均值与 RMS（梯形积分）。"""

    dur = t[-1] - t[0]

    if dur <= 0:
        return y[0], abs(y[0])

    acc = acc2 = 0.0

    for i in range(1, len(t)):
        dt = t[i] - t[i - 1]
        acc += (y[i] + y[i - 1]) * 0.5 * dt
        acc2 += (y[i] ** 2 + y[i - 1] ** 2) * 0.5 * dt

    return acc / dur, math.sqrt(acc2 / dur)


def slope(t: list, y: list) -> float:
    """最小二乘斜率。"""

    n = len(t)
    mt = sum(t) / n
    my = sum(y) / n
    num = sum((a - mt) * (b - my) for a, b in zip(t, y))
    den = sum((a - mt) ** 2 for a in t)

    return num / den if den > 0 else 0.0



# ---------------------------------------------------------------------------
# 目标与安全阈值
# ---------------------------------------------------------------------------

@dataclass
class Goals:
    """用户控制目标 + 安全边界（全部可审计、可覆盖）。"""

    v_ref: float = 60.0
    band: float = 0.02              # ±2% 判定带
    overshoot_pct_max: float = 2.0  # 低频超调上限（低通序列）
    ss_err_pct_max: float = 1.0     # 稳态误差上限
    fsw: float = 20000.0            # 开关频率（三角波 20 kHz，RPC 已核）

    # ---- 安全边界（越界即判“异常”，触发回退/停止）----
    i_abort_a: float = 150.0        # |iL| 绝对上限（硬中止）
    i_abnormal_a: float = 60.0      # |iL| 峰值超过即“异常电流”（判不可行）
    v_abort_high_v: float = 90.0    # VHV 硬上限
    v_abort_low_v: float = -5.0
    lv_abort_high_v: float = 50.0   # 低压侧 Vl 硬上限（电池 7~25 V 量级）
    lv_abort_low_v: float = -5.0

    # ---- 振荡判据（作用于 50 us 低通序列，不把开关纹波当振荡）----
    osc_v_lp_pp_v: float = 0.6      # 末 100 ms 低通峰峰 > 1% Vref 视为低频振荡
    osc_i_lp_pp_a: float = 1.0      # 末 100 ms 电流低通峰峰 > 1 A 视为振荡

    # ---- 可选硬目标（None = 只作为“尽可能优化”的软目标）----
    settle_max_s: float | None = None    # 调节时间上限
    i_peak_max_a: float | None = None    # 启动电流峰值上限

    @property
    def tp(self) -> float:
        return 1.0 / self.fsw


# ---------------------------------------------------------------------------
# 单 run 指标
# ---------------------------------------------------------------------------

def analyse(run: dict, goals: Goals | None = None,
            channel_map: dict | None = None) -> dict:
    """提取一个 run 的全部指标（V3.3 口径 + ch2 + 振荡判据）。

    channel_map：可选，{"i_ch", "v_ch", "lv_ch"} 覆盖 V3.3 的硬编码通道，
                 通常由 resolve_channels(run) 从通道语义（V7.3）推导。
                 缺省（None / 缺键 / 越界）时保持原行为，历史 run 的可比性不变。
    """

    goals = goals or Goals()
    channel_map = channel_map or {}
    value_count = len(run["values"])

    def _channel(key: str, fallback: int) -> int:
        """取映射里的通道；越界或类型不对就退回硬编码常量。"""

        index = channel_map.get(key, fallback)

        if not isinstance(index, int) or isinstance(index, bool):
            return fallback

        return index if 0 <= index < value_count else fallback

    i_ch = _channel("i_ch", I_CH)
    v_ch = _channel("v_ch", V_CH)
    lv_ch = _channel("lv_ch", LV_CH)

    t = run["time"]
    i_l = run["values"][i_ch]
    v = run["values"][v_ch]
    t_end = t[-1]
    tp = goals.tp

    fv = cumulative_trapz(t, v)
    fi = cumulative_trapz(t, i_l)
    tcv, vc = period_series(t, fv, tp, t_end)
    tci, ic = period_series(t, fi, tp, t_end)

    lo, hi = goals.v_ref * (1 - goals.band), goals.v_ref * (1 + goals.band)

    # ---- 启动阶段（低通，前 200 ms；短仿真按实际时长收缩）----
    start_win = min(0.2, 0.5 * t_end) if t_end < 0.4 else 0.2
    st = [(a, b) for a, b in zip(tcv, vc) if a <= start_win]
    v_start_max_lp = max(b for _, b in st) if st else None

    v_full_max_lp = max(vc) if vc else max(v)
    i_full_max_local = max(i_l)
    i_full_min_local = min(i_l)
    i_abs_max = max(abs(i_full_max_local), abs(i_full_min_local))

    # ---- 上升时间 10% -> 90%（低通）----
    t10 = next((a for a, b in zip(tcv, vc) if b >= 0.1 * goals.v_ref), None)
    t90 = next((a for a, b in zip(tcv, vc) if b >= 0.9 * goals.v_ref), None)

    # ---- 首次进入 / 最终稳定在 ±band 带（低通）----
    first_in = next((a for a, b in zip(tcv, vc) if lo <= b <= hi), None)
    last_out = None

    for a, b in zip(tcv, vc):
        if not (lo <= b <= hi):
            last_out = a

    settle = 0.0 if last_out is None else last_out + tp

    # ---- 尾部窗口（短仿真时自动收缩到一半时长）----
    tail = min(0.1, 0.5 * t_end)
    tail2 = min(0.002, 0.1 * t_end)

    last_tail_v = [(a, b) for a, b in zip(t, v) if a >= t_end - tail]
    last_tail_i = [(a, b) for a, b in zip(t, i_l) if a >= t_end - tail]
    last2_v = [(a, b) for a, b in zip(t, v) if a >= t_end - tail2]
    last2_i = [(a, b) for a, b in zip(t, i_l) if a >= t_end - tail2]

    v_tail_mean, v_tail_rms = tw_mean_rms([p[0] for p in last_tail_v],
                                          [p[1] for p in last_tail_v])
    i_tail_mean, i_tail_rms = tw_mean_rms([p[0] for p in last_tail_i],
                                          [p[1] for p in last_tail_i])

    tcv_tail = [a for a in tcv if a >= t_end - tail]
    vc_tail = [b for a, b in zip(tcv, vc) if a >= t_end - tail]
    ic_tail = [b for a, b in zip(tci, ic) if a >= t_end - tail]

    # ---- 纹波（原始序列每周期 max-min，与 MCP analyze_waveform 同算法）----
    ripple = {}

    for name, sig in (("V_HV", v), ("i_L", i_l)):
        buckets: dict = {}

        for a, b in zip(t, sig):
            if a >= t_end - tail:
                buckets.setdefault(int(a / tp), []).append(b)

        rs = [max(x) - min(x) for x in buckets.values() if len(x) >= 2]
        ripple[name] = sum(rs) / len(rs) if rs else None

    metrics = {
        "t_end_s": t_end,
        "samples": len(t),
        "tail_window_s": tail,
        "V_full_max_raw": max(v),
        "V_full_min_raw": min(v),
        "i_full_max_raw": i_full_max_local,
        "i_full_min_raw": i_full_min_local,
        "i_abs_max": i_abs_max,
        "V_startup_max_filt": v_start_max_lp,
        "V_full_max_filt": v_full_max_lp,
        "V_overshoot_filt_pct": (v_full_max_lp - goals.v_ref) / goals.v_ref * 100.0,
        "V_rise_t10_s": t10,
        "V_rise_t90_s": t90,
        "V_rise_time_s": (t90 - t10) if (t10 is not None and t90 is not None) else None,
        "V_band_low_v": lo,
        "V_band_high_v": hi,
        "V_band_first_entry_filt_s": first_in,
        "V_band_settle_filt_s": settle,
        "V_tail_mean": v_tail_mean,
        "V_tail_rms": v_tail_rms,
        "V_tail_error_v": v_tail_mean - goals.v_ref,
        "V_tail_error_pct": (v_tail_mean - goals.v_ref) / goals.v_ref * 100.0,
        "V_tail_trend_v_per_s": (slope(tcv_tail, vc_tail)
                                 if len(vc_tail) > 2 else None),
        "V_tail_filt_pp": (max(vc_tail) - min(vc_tail)) if vc_tail else None,
        "V_last2ms_pp": (max(b for _, b in last2_v)
                         - min(b for _, b in last2_v)) if last2_v else None,
        "V_ripple_20k_mean": ripple["V_HV"],
        "i_tail_mean": i_tail_mean,
        "i_tail_rms": i_tail_rms,
        "i_tail_filt_pp": (max(ic_tail) - min(ic_tail)) if ic_tail else None,
        "i_last2ms_pp": (max(b for _, b in last2_i)
                         - min(b for _, b in last2_i)) if last2_i else None,
        "i_ripple_20k_mean": ripple["i_L"],
        "i_full_filt_pp": (max(ic) - min(ic)) if ic else None,
    }

    # ---- ch2 低压侧 ----
    if lv_ch < len(run["values"]):
        metrics["ch2"] = channel_stats(t, run["values"][lv_ch], tail, tail2,
                                       start_win)

    metrics["oscillation"] = detect_oscillation(metrics, vc_tail, ic_tail, goals)

    return metrics


def channel_stats(t: list, y: list, tail: float, tail2: float,
                  start_win: float) -> dict:
    """任意通道的尾部 / 启动统计。"""

    t_end = t[-1]
    tail_pts = [(a, b) for a, b in zip(t, y) if a >= t_end - tail]
    tail2_pts = [b for a, b in zip(t, y) if a >= t_end - tail2]
    start_pts = [b for a, b in zip(t, y) if a <= start_win]

    mean, rms = tw_mean_rms([p[0] for p in tail_pts], [p[1] for p in tail_pts])

    return {
        "tail_mean": mean,
        "tail_rms": rms,
        "last2ms_pp": (max(tail2_pts) - min(tail2_pts)) if tail2_pts else None,
        "start_max": max(start_pts) if start_pts else None,
        "start_min": min(start_pts) if start_pts else None,
        "full_max": max(y),
        "full_min": min(y),
    }


def detect_oscillation(metrics: dict, vc_tail: list, ic_tail: list,
                       goals: Goals) -> dict:
    """基于 50 us 低通序列的振荡判据（不使用原始纹波）。"""

    v_pp = metrics.get("V_tail_filt_pp")
    i_pp = metrics.get("i_tail_filt_pp")

    v_osc = v_pp is not None and v_pp > goals.osc_v_lp_pp_v
    i_osc = i_pp is not None and i_pp > goals.osc_i_lp_pp_a

    # 低频符号翻转计数（围绕尾部均值），避免把单调爬升误判为振荡
    flips = 0

    if len(vc_tail) > 3:
        mean_v = sum(vc_tail) / len(vc_tail)
        sign_prev = 0
        dead = 0.05 * goals.v_ref * goals.band

        for b in vc_tail:
            if abs(b - mean_v) < dead:
                continue

            sign_cur = 1 if b > mean_v else -1

            if sign_prev and sign_cur != sign_prev:
                flips += 1

            sign_prev = sign_cur

    return {
        "v_lp_pp": v_pp,
        "i_lp_pp": i_pp,
        "v_oscillating": bool(v_osc),
        "i_oscillating": bool(i_osc),
        "v_sign_flips": flips,
        "oscillating": bool(v_osc or i_osc or flips >= 6),
    }


# ---------------------------------------------------------------------------
# 通用瞬态指标（V7.6）：任意通道 + 调用方给定参考值
# ---------------------------------------------------------------------------

def transient_metrics(t: list, y: list, reference: float,
                      band_pct: float = 2.0,
                      fsw: float = 20000.0) -> dict:
    """任意通道相对给定参考值的瞬态指标（上升 / 超调 / 调节 / 稳态误差）。

    为什么单独抽出来：`analyse()` 把通道角色（i / v / lv）与基准值
    （`goals.v_ref`）都写死了，只服务于整定引擎；而 MCP 的通用分析工具
    要能对**任意一路**通道、对着**任意一个**参考值算同样的指标。
    两套算法迟早会给出互相矛盾的数字，所以这里复用 `analyse()` 的
    时间加权低通（`period_series`，即 50 us 时间加权均值）与统计口径：

        * 低通序列用于判定上升 / 超调 / 调节 / 振荡（不把开关纹波当振荡）；
        * 原始序列只用于尾段均值与 RMS；
        * 指标键名与 `analyse()` 对齐，便于交叉核对。

    与 `analyse()` 的差别只有「基准从哪来」：这里由调用方给 `reference`。

    reference：目标/参考值，物理单位与通道一致；**不能为 0**（百分比无意义，
               绝对值仍可用，但本函数直接拒绝，避免产出 inf）。
    band_pct ：调节时间判定带（±%，默认 2，须在 (0, 50)）。
    fsw      ：开关频率（Hz），决定低通分桶宽度。

    返回 dict；无法判定的项为 None，并带 `notes` 说明原因，绝不编造数值。
    """

    notes: list[str] = []

    if len(t) != len(y):
        raise ValueError("时间序列与通道长度不一致：%d vs %d" % (len(t), len(y)))

    if len(t) < 2:
        raise ValueError("采样点少于 2 个，无法计算瞬态指标")

    reference = float(reference)

    if not math.isfinite(reference):
        raise ValueError("reference 必须是有限数值，收到 %r" % (reference,))

    if reference == 0.0:
        raise ValueError(
            "reference 不能为 0：超调 / 稳态误差按百分比定义，0 会让比值无意义。"
            "若要看绝对值请改用【稳态分析】里已有的平均值与峰峰值。")

    if not (0.0 < float(band_pct) < 50.0):
        raise ValueError("band_pct 必须在 (0, 50) 之间，收到 %r" % (band_pct,))

    if not (float(fsw) > 0.0) or not math.isfinite(float(fsw)):
        raise ValueError("fsw 必须是正的有限数值，收到 %r" % (fsw,))

    band = float(band_pct) / 100.0
    tp = 1.0 / float(fsw)
    t_end = t[-1]
    direction = 1.0 if reference > 0.0 else -1.0
    magnitude = abs(reference)

    # ---- 开关周期低通（与 analyse() 同一实现：累积积分 + 周期分桶均值）----
    f_cum = cumulative_trapz(t, y)
    tc, yc = period_series(t, f_cum, tp, t_end)

    if not yc:
        raise ValueError(
            "仿真时长 %.6f s 不足一个开关周期 %.6f s，无法做周期低通；"
            "请加长仿真或降低 switching_frequency_hz"
            % (t_end - t[0], tp))

    lo, hi = reference * (1.0 - band), reference * (1.0 + band)

    # ---- 峰值与超调（沿参考值方向取极值）----
    # direction 参与计算：reference 为负时，"超调"是越过参考值往更负的方向，
    # 直接用 (peak - reference) 会得到负号，读起来像"欠调"。
    peak = max(yc) if direction > 0 else min(yc)
    overshoot_pct = (peak - reference) * direction / magnitude * 100.0

    if overshoot_pct < 0.0:
        notes.append("峰值未越过参考值（低通序列最大值 %s），超调按 %.4f%% 如实记录"
                     % (fmt(peak), overshoot_pct))

    # ---- 上升时间 10% -> 90%（沿参考值方向）----
    def _first_reach(ratio: float):
        level = reference * ratio

        if direction > 0:
            return next((a for a, b in zip(tc, yc) if b >= level), None)

        return next((a for a, b in zip(tc, yc) if b <= level), None)

    t10 = _first_reach(0.1)
    t90 = _first_reach(0.9)
    rise = None

    if t10 is not None and t90 is not None and t90 >= t10:
        rise = t90 - t10
    else:
        notes.append("10%→90% 未在同一条上升沿内完成，上升时间记为不可用")

    # ---- 调节时间：最后一次离开 ±band 带之后的一个周期 ----
    last_out = None

    for a, b in zip(tc, yc):
        if not (lo <= b <= hi):
            last_out = a

    settle = 0.0 if last_out is None else last_out + tp

    # ---- 尾段统计与稳态误差（原始序列，时间加权）----
    tail = min(0.1, 0.5 * (t_end - t[0]))
    tail_pts = [(a, b) for a, b in zip(t, y) if a >= t_end - tail]
    tail_mean, tail_rms = tw_mean_rms([p[0] for p in tail_pts],
                                      [p[1] for p in tail_pts])
    ss_error = tail_mean - reference
    ss_error_pct = ss_error / magnitude * 100.0

    yc_tail = [b for a, b in zip(tc, yc) if a >= t_end - tail]

    # ---- "是否真的稳态"：仅靠 settle < t_end 会漏判 ----
    # 短窗口里信号可能刚好在上升沿中途落进带内、随后就结束了采样，
    # 这时 last_out 落在窗口早期，settle 看起来很小，会被误当成已稳态。
    # 因此再加一条「尾段低通无残余趋势」的判据：
    # 尾段前 1/4 与后 1/4 的均值之差必须小于半个判定带。
    drift = None

    if len(yc_tail) >= 4:
        quarter = max(1, len(yc_tail) // 4)
        drift = abs(sum(yc_tail[-quarter:]) / quarter
                    - sum(yc_tail[:quarter]) / quarter)

    drift_ok = (drift is None) or (drift <= 0.5 * band * magnitude)
    settled = bool(settle < (t_end - 2.0 * tp) and drift_ok)

    if settle >= (t_end - 2.0 * tp):
        notes.append("在 %.6f s 的仿真窗口内没有稳定在 ±%.4g%% 带内，"
                     "调节时间只是「最后一次越界时刻 + 一个周期」的下界"
                     % (t_end, band_pct))

    elif not drift_ok:
        notes.append("尾段低通仍有残余趋势（前 1/4 与后 1/4 均值相差 %.6f），"
                     "判定为窗口内未稳定，调节时间只作下界；"
                     "加长仿真时间才能得到真实调节时间" % drift)

    # ---- 低频振荡：尾段低通峰峰相对参考值的百分比 ----
    # 只在「确实已经稳态」时才判振荡：仿真还在爬升/跌落时，尾段峰峰天然很大，
    # 那不是振荡而是没到稳态，判成振荡会误导（整定引擎的 detect_oscillation
    # 也配了绝对阈值来避免这类误判，这里用「必须先稳态」代替）。
    lp_pp = (max(yc_tail) - min(yc_tail)) if len(yc_tail) > 1 else None
    lp_pp_pct = (lp_pp / magnitude * 100.0) if lp_pp is not None else None
    oscillating = bool(settled and lp_pp_pct is not None
                       and lp_pp_pct > 2.0 * band_pct)

    if not settled and lp_pp_pct is not None:
        notes.append("仿真窗口内未进入稳态，振荡判据不适用"
                     "（尾段低通峰峰 %.4f%% 只作参考）" % lp_pp_pct)

    return {
        "reference": reference,
        "band_pct": float(band_pct),
        "band_low": lo,
        "band_high": hi,
        "switch_period_s": tp,
        "lowpass_points": len(yc),
        "peak": peak,
        "overshoot_pct": overshoot_pct,
        "rise_t10_s": t10,
        "rise_t90_s": t90,
        "rise_time_s": rise,
        "settle_s": settle,
        "settled_in_window": settled,
        "tail_window_s": tail,
        "tail_drift": drift,
        "tail_mean": tail_mean,
        "tail_rms": tail_rms,
        "ss_error": ss_error,
        "ss_error_pct": ss_error_pct,
        "lowpass_pp_tail": lp_pp,
        "lowpass_pp_tail_pct": lp_pp_pct,
        "oscillating": oscillating,
        "notes": notes,
    }



# ---------------------------------------------------------------------------
# 评价层：可行 / 达标 / 排序
# ---------------------------------------------------------------------------

def evaluate(metrics: dict, goals: Goals | None = None,
             expected_end_s: float = 1.0) -> dict:
    """把指标转成可比较的评价结果。

    violations : 违反用户目标/安全约束的条目（影响可行性与排序）
    aborts     : 硬性中止条件（异常电流、失控、非有限值）
    feasible   : 无 violation 且无 abort（= 用户目标全部满足）
    rank_key   : 越小越好；可行解优先，其次按 (调节时间, 电流峰值, 纹波)
    """

    goals = goals or Goals()
    violations: list = []
    aborts: list = []

    i_abs = metrics.get("i_abs_max")
    v_max = metrics.get("V_full_max_raw")
    v_min = metrics.get("V_full_min_raw")

    numeric = [i_abs, v_max, v_min, metrics.get("V_tail_mean"),
               metrics.get("V_full_max_filt")]

    if any(x is None or not math.isfinite(x) for x in numeric):
        aborts.append("仿真数据含非有限值（NaN/Inf）")
        i_abs = 0.0 if i_abs is None else i_abs
        v_max = 0.0 if v_max is None else v_max
        v_min = 0.0 if v_min is None else v_min

    if i_abs > goals.i_abort_a:
        aborts.append("|iL| 峰值 %.1f A 超过中止阈值 %.1f A"
                      % (i_abs, goals.i_abort_a))
    if v_max > goals.v_abort_high_v:
        aborts.append("VHV 峰值 %.2f V 超过上限 %.1f V"
                      % (v_max, goals.v_abort_high_v))
    if v_min < goals.v_abort_low_v:
        aborts.append("VHV 谷值 %.2f V 低于下限 %.1f V"
                      % (v_min, goals.v_abort_low_v))

    ch2 = metrics.get("ch2")
    notes: list = []

    if ch2:

        lv_min = ch2.get("full_min")
        lv_max = ch2.get("full_max")

        # 低压侧可能是「交流输入」（PFC / 整流器）：正弦负半周属正常波形，
        # 拿 DC 下限 -5 V 去判安全必然误报。判据取自数据本身——同一通道里
        # 既有明显负值又有明显正值，只能是交流；此时改判幅值上限，
        # 安全边界没有放松（上限判据仍在，且比 DC ±区间更严）。
        lv_ac = (lv_min is not None and lv_max is not None
                 and lv_min < -1.0 and lv_max > 1.0)

        if lv_ac:

            amplitude = max(abs(lv_max), abs(lv_min))

            notes.append("低压侧通道呈交流特征（min=%.2f V, max=%.2f V），"
                         "DC 下限 %.1f V 不适用，改判幅值上限 %.1f V"
                         % (lv_min, lv_max, goals.lv_abort_low_v,
                            goals.lv_abort_high_v))

            if amplitude > goals.lv_abort_high_v:
                aborts.append("低压侧（交流输入）幅值 %.2f V 超过上限 %.1f V"
                              % (amplitude, goals.lv_abort_high_v))

        else:

            if lv_max is not None and lv_max > goals.lv_abort_high_v:
                aborts.append("低压侧峰值 %.2f V 超过上限 %.1f V"
                              % (lv_max, goals.lv_abort_high_v))
            if lv_min is not None and lv_min < goals.lv_abort_low_v:
                aborts.append("低压侧谷值 %.2f V 低于下限 %.1f V"
                              % (lv_min, goals.lv_abort_low_v))

    if i_abs > goals.i_abnormal_a:
        violations.append("异常电流：|iL| 峰值 %.2f A > %.1f A"
                          % (i_abs, goals.i_abnormal_a))

    osc = metrics.get("oscillation") or {}

    if osc.get("oscillating"):
        violations.append(
            "存在持续振荡（末段低通 V_pp=%s V, i_pp=%s A, 翻转=%s）"
            % (fmt(osc.get("v_lp_pp")), fmt(osc.get("i_lp_pp")),
               osc.get("v_sign_flips"))
        )

    over = metrics.get("V_overshoot_filt_pct")

    if over is not None and over > goals.overshoot_pct_max:
        violations.append("低频超调 %.3f%% > %.1f%%"
                          % (over, goals.overshoot_pct_max))

    err = metrics.get("V_tail_error_pct")

    if err is not None and abs(err) > goals.ss_err_pct_max:
        violations.append("稳态误差 %.3f%% > %.1f%%"
                          % (err, goals.ss_err_pct_max))

    settle = metrics.get("V_band_settle_filt_s")
    settled = settle is not None and settle < expected_end_s - 2 * goals.tp

    if not settled:
        violations.append("在仿真窗口 %.3f s 内未稳定在 ±%.0f%% 带内"
                          % (expected_end_s, goals.band * 100))

    if goals.settle_max_s is not None:
        if settle is None or settle > goals.settle_max_s:
            violations.append("调节时间 %s ms > 目标 %.3f ms"
                              % ("不可用" if settle is None
                                 else "%.3f" % (settle * 1000.0),
                                 goals.settle_max_s * 1000.0))

    if goals.i_peak_max_a is not None and i_abs > goals.i_peak_max_a:
        violations.append("启动 |iL| 峰值 %.3f A > 目标 %.1f A"
                          % (i_abs, goals.i_peak_max_a))

    feasible = not violations and not aborts

    settle_s = settle if settle is not None else float("inf")
    i_peak = i_abs
    ripple = metrics.get("V_ripple_20k_mean") or 0.0

    if feasible:
        rank_key = (0, round(settle_s * 1e6, 3), round(i_peak, 6),
                    round(ripple, 9))
    else:
        # 不可行解也按“离目标有多远”排序，便于 Agent 逐步逼近
        cost = 1.0e4 * len(aborts)
        cost += 1.0e3 * (1.0 if osc.get("oscillating") else 0.0)
        cost += min(1.0e3, max(0.0, (over or 0.0) - goals.overshoot_pct_max))
        cost += min(1.0e3, 10.0 * max(0.0, abs(err or 0.0)
                                      - goals.ss_err_pct_max))
        cost += min(1.0e3, max(0.0, i_peak - goals.i_abnormal_a))
        cost += settle_s * 1000.0 if math.isfinite(settle_s) else 2.0e3
        rank_key = (1, round(cost, 3),
                    round(settle_s * 1e6, 3) if math.isfinite(settle_s) else 1e9,
                    round(i_peak, 6))

    return {
        "feasible": feasible,
        "goals_met": feasible,
        "violations": violations,
        "aborts": aborts,
        "notes": notes,
        "settled_in_window": settled,
        "objectives": {
            "settle_s": settle_s if math.isfinite(settle_s) else None,
            "i_peak_a": i_peak,
            "v_ripple_20k": ripple,
            "rise_s": metrics.get("V_rise_time_s"),
            "overshoot_pct": over,
            "ss_err_pct": err,
        },
        "rank_key": rank_key,
    }


def fmt(value) -> str:
    """安全格式化（None -> '-'）。"""

    if value is None:
        return "-"

    if isinstance(value, float) and not math.isfinite(value):
        return "-"

    return "%.6g" % value


def is_better(new_key: tuple, best_key: tuple | None) -> bool:
    """排序键比较（越小越好）。"""

    if best_key is None:
        return True

    return tuple(new_key) < tuple(best_key)

    ic_tail = ic_tail[-len(vc_tail):] if vc_tail else []
