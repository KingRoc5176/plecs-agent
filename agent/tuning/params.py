"""V4.0 自动整定的数值侧：参数表示、安全边界、去重与数值搜索辅助。

设计分工（对应任务第四节）：
- LLM   ：读指标 → 诊断主要问题 → 决定调哪个环、调多少、给出具体 Kp/Ki；
- 本模块 ：只做约束检查（正数/有限/边界）、重复实验拦截、以及**基于已有真实
           数据**的局部梯度建议（供 LLM 参考，不代替 LLM 决策）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass


KD_FIXED = 0.0

# 软件搜索边界：相对“当前参数”的 0.1~5 倍（任务第六节给出的默认边界）
BOUND_LOW_FACTOR = 0.1
BOUND_HIGH_FACTOR = 5.0

# 绝对安全网（防止越界到不受控范围）
ABS_MAX_GAIN = 1.0e4
ABS_MIN_GAIN = 1.0e-6


class GuardError(ValueError):
    """参数不合法（结构性错误，不可通过裁剪修复）。"""


@dataclass(frozen=True)
class ParamSet:
    """双闭环参数（Kd 恒为 0，不参与搜索）。"""

    v_kp: float
    v_ki: float
    i_kp: float
    i_ki: float

    def as_dict(self) -> dict:
        return {
            "voltage": {"kp": self.v_kp, "ki": self.v_ki, "kd": KD_FIXED},
            "current": {"kp": self.i_kp, "ki": self.i_ki, "kd": KD_FIXED},
        }

    def as_vector(self) -> list:
        return [self.v_kp, self.v_ki, self.i_kp, self.i_ki]

    def key(self, digits: int = 9) -> tuple:
        return tuple(round(x, digits) for x in self.as_vector())

    def describe(self) -> str:
        return ("电压环 Kp=%.7g/Ki=%.7g ｜ 电流环 Kp=%.7g/Ki=%.7g"
                % (self.v_kp, self.v_ki, self.i_kp, self.i_ki))

    def log_vector(self) -> list:
        return [math.log10(x) for x in self.as_vector()]

    @staticmethod
    def from_log_vector(vec: list) -> "ParamSet":
        return ParamSet(*(10.0 ** x for x in vec))


def parse_params(raw: dict) -> ParamSet:
    """把 LLM 返回的 JSON 片段转成 ParamSet（严格校验）。"""

    if not isinstance(raw, dict):
        raise GuardError("参数载体不是对象：%r" % (raw,))

    try:
        v = raw["voltage"]
        i = raw["current"]
        values = [float(v["kp"]), float(v["ki"]),
                  float(i["kp"]), float(i["ki"])]
    except (KeyError, TypeError, ValueError) as exc:
        raise GuardError("缺少 voltage.kp/ki 或 current.kp/ki：%s" % exc) from exc

    for name, value in zip(("电压Kp", "电压Ki", "电流Kp", "电流Ki"), values):
        if not math.isfinite(value):
            raise GuardError("%s 不是有限数：%r" % (name, value))
        if value <= 0.0:
            raise GuardError("%s 必须为正数：%r" % (name, value))
        if value < ABS_MIN_GAIN or value > ABS_MAX_GAIN:
            raise GuardError("%s=%.3g 超出绝对安全范围 [%.0e, %.0e]"
                             % (name, value, ABS_MIN_GAIN, ABS_MAX_GAIN))

    return ParamSet(*values)


def bound_violations(proposed: ParamSet, reference: ParamSet,
                     low: float = BOUND_LOW_FACTOR,
                     high: float = BOUND_HIGH_FACTOR) -> list:
    """相对参考点（当前/历史最优参数）的边界检查，返回问题列表。"""

    issues = []
    names = ("电压Kp", "电压Ki", "电流Kp", "电流Ki")

    for name, new, ref in zip(names, proposed.as_vector(),
                              reference.as_vector()):
        lo, hi = ref * low, ref * high

        if new < lo * (1 - 1e-9) or new > hi * (1 + 1e-9):
            issues.append(
                "%s=%.7g 超出 [%.0f%%, %.0f%%]×当前值(%.7g) 的边界 [%.7g, %.7g]"
                % (name, new, low * 100, high * 100, ref, lo, hi)
            )

    return issues


def clamp_to_bounds(proposed: ParamSet, reference: ParamSet,
                    low: float = BOUND_LOW_FACTOR,
                    high: float = BOUND_HIGH_FACTOR) -> tuple:
    """把越界参数裁到边界上，返回 (新参数, 裁剪说明)。"""

    out = []
    notes = []
    names = ("电压Kp", "电压Ki", "电流Kp", "电流Ki")

    for name, new, ref in zip(names, proposed.as_vector(),
                              reference.as_vector()):
        lo, hi = ref * low, ref * high
        clipped = min(max(new, lo), hi)

        if abs(clipped - new) > 1e-12 * max(1.0, abs(new)):
            notes.append("%s %.7g -> %.7g（裁到边界）" % (name, new, clipped))

        out.append(clipped)

    return ParamSet(*out), notes


def is_duplicate(proposed: ParamSet, tried: list, rel_tol: float = 1e-6) -> bool:
    """与已做过的实验是否重复（相对容差比较）。"""

    for item in tried:
        same = True

        for a, b in zip(proposed.as_vector(), item.as_vector()):
            if abs(a - b) > rel_tol * max(abs(a), abs(b), 1e-12):
                same = False
                break

        if same:
            return True

    return False


def diff_text(new: ParamSet, old: ParamSet) -> str:
    """给出参数相对变化，便于日志与记录。"""

    names = ("电压Kp", "电压Ki", "电流Kp", "电流Ki")
    parts = []

    for name, a, b in zip(names, new.as_vector(), old.as_vector()):
        ratio = a / b if b else float("inf")
        parts.append("%s ×%.3g" % (name, ratio))

    return "，".join(parts)
