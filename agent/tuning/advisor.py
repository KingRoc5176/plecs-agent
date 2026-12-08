"""数值搜索辅助：基于**已有真实数据**的局部梯度建议。

这不是“固定候选列表”，也不是“每轮固定乘系数”：
它把已完成的实验点（log10 参数 → 综合代价）做带岭项的最小二乘拟合，
用拟合出的局部梯度给出一个方向建议；步长由拟合系数量级决定，
最终参数仍然由 LLM 结合控制结构分析决定（本模块只提供参考与约束）。
"""

from __future__ import annotations

import math

from .params import ParamSet, clamp_to_bounds


class NumericAdvisor:
    """维护实验点并给出局部梯度方向建议。"""

    def __init__(self, min_points: int = 3, ridge: float = 1e-3) -> None:
        self._points: list = []      # (ParamSet, score, feasible, label)
        self._min_points = min_points
        self._ridge = ridge

    # --------------------------------------------------
    # 记录与代价
    # --------------------------------------------------

    def add(self, params: ParamSet, evaluation: dict, label: str = "") -> None:
        self._points.append((params, self.cost(evaluation),
                             bool(evaluation.get("feasible")), label))

    @staticmethod
    def cost(evaluation: dict) -> float:
        """把评价结果压成标量代价（越小越好）。

        权重体现用户优先级：先可行，再调节时间，最后电流峰值与纹波。
        不可行解加一个大常数，使梯度方向自动远离它们。
        """

        obj = evaluation.get("objectives") or {}
        settle = obj.get("settle_s")
        settle_ms = 1000.0 * settle if settle is not None else 2000.0
        i_peak = obj.get("i_peak_a") or 0.0
        ripple = obj.get("v_ripple_20k") or 0.0

        base = settle_ms + 1.0 * i_peak + 100.0 * ripple

        if not evaluation.get("feasible"):
            base += 1.0e4 + 1.0e3 * len(evaluation.get("violations") or [])
            base += 1.0e5 * len(evaluation.get("aborts") or [])

        return float(base)

    @property
    def size(self) -> int:
        return len(self._points)

    # --------------------------------------------------
    # 建议
    # --------------------------------------------------

    def suggest(self, reference: ParamSet) -> dict | None:
        """给出方向建议；样本不足时返回 None。"""

        usable = [(p, s, lab) for p, s, feas, lab in self._points]

        if len(usable) < self._min_points:
            return None

        # 去重（同一参数只保留最新一次）
        unique: dict = {}

        for params, score, label in usable:
            unique[params.key(7)] = (params, score, label)

        usable = list(unique.values())

        if len(usable) < self._min_points:
            return None

        xs = [p.log_vector() + [1.0] for p, _, _ in usable]
        ys = [s for _, s, _ in usable]
        weights = self._fit(xs, ys)

        if weights is None:
            return None

        grad = weights[:4]
        grad_max = max(abs(g) for g in grad)

        if not math.isfinite(grad_max) or grad_max < 1e-9:
            return None

        # 沿负梯度方向走一步；最大分量对应 10^0.2 ≈ 1.58 倍变化
        step_cap = 0.2
        steps = [(-g / grad_max) * step_cap for g in grad]
        target_log = [math.log10(x) + d for x, d in zip(reference.as_vector(),
                                                       steps)]
        proposed = ParamSet.from_log_vector(target_log)
        proposed, clipped = clamp_to_bounds(proposed, reference)

        ratios = ["%s×%.3f" % (name, new / old)
                  for name, new, old in zip(("电压Kp", "电压Ki", "电流Kp", "电流Ki"),
                                            proposed.as_vector(),
                                            reference.as_vector())]

        return {
            "params": proposed,
            "coefficients": {name: w for name, w in zip(
                ("log10电压Kp", "log10电压Ki", "log10电流Kp", "log10电流Ki", "偏置"),
                weights)},
            "cost_weights_note": "代价 = 调节时间(ms) + 1.0×|iL|峰值(A) "
                                 "+ 100×V纹波(V)；不可行解额外罚 1e4+",
            "step_log10": {name: d for name, d in zip(
                ("电压Kp", "电压Ki", "电流Kp", "电流Ki"), steps)},
            "ratio_to_reference": ratios,
            "clipped": clipped,
            "n_points": len(usable),
            "r2": self._r2(xs, ys, weights),
            "text": ("数值辅助建议（仅方向参考，%s可信度）：%s；基于 %d 个真实"
                     "实验点的 log 空间局部梯度，R²=%.3f"
                     % ("高" if self._r2(xs, ys, weights) >= 0.5
                        else ("中" if self._r2(xs, ys, weights) >= 0.2
                              else "低"),
                        "，".join(ratios), len(usable),
                        self._r2(xs, ys, weights))),
        }

    # --------------------------------------------------
    # 岭回归（纯 Python 正规方程 + 高斯消元）
    # --------------------------------------------------

    def _fit(self, xs: list, ys: list) -> list | None:
        n, m = len(xs), len(xs[0])
        y_mean = sum(ys) / n
        yc = [y - y_mean for y in ys]

        xtx = [[0.0] * m for _ in range(m)]
        xty = [0.0] * m

        for row, y in zip(xs, yc):
            for a in range(m):
                xty[a] += row[a] * y

                for b in range(m):
                    xtx[a][b] += row[a] * row[b]

        scale = max(abs(xtx[i][i]) for i in range(m)) or 1.0

        for i in range(m):
            xtx[i][i] += self._ridge * scale

        beta = _solve(xtx, xty)

        if beta is None:
            return None

        return beta + [y_mean]

    @staticmethod
    def _r2(xs: list, ys: list, weights: list) -> float:
        n = len(ys)
        y_mean = sum(ys) / n
        ss_res = ss_tot = 0.0

        for row, y in zip(xs, ys):
            pred = sum(w * v for w, v in zip(weights, row))
            ss_res += (y - pred) ** 2
            ss_tot += (y - y_mean) ** 2

        return 1.0 - ss_res / ss_tot if ss_tot > 0 else 0.0


def _solve(a: list, b: list) -> list | None:
    """高斯消元（带部分主元）解 m×m 线性方程组。"""

    m = len(b)
    mat = [row[:] + [b[i]] for i, row in enumerate(a)]

    for col in range(m):
        pivot = max(range(col, m), key=lambda r: abs(mat[r][col]))

        if abs(mat[pivot][col]) < 1e-14:
            return None

        mat[col], mat[pivot] = mat[pivot], mat[col]

        for row in range(m):
            if row == col:
                continue

            factor = mat[row][col] / mat[col][col]

            if factor == 0.0:
                continue

            for k in range(col, m + 1):
                mat[row][k] -= factor * mat[col][k]

    return [mat[i][m] / mat[i][i] for i in range(m)]
