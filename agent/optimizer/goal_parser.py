"""控制目标解析（V4.1）：把一句自然语言目标变成可执行的结构化目标。

为什么需要它：任务要求「打开项目、输入一句话就能跑完整流程」。目标解析是第 1 步
（理解用户控制目标），必须由代码确定性地完成，而不是靠对话上下文记忆。

解析规则（确定性、可测试，不调用 LLM）：
    - 母线电压：   “稳定在 60 V” / “60V” / “母线电压 60 伏”
    - 超调上限：   “超调不超过 2%”
    - 稳态误差：   “稳态误差 ≤1%”
    - 调节时间：   “调节时间 20 ms”（ms/毫秒/s/秒）
    - 电流峰值：   “启动电流不超过 30 A”

未出现的项保持 None，由调用方沿用默认值并**如实记录**“该目标由默认值给出”，
绝不凭空假设用户想要什么。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field


NUM = r"([0-9]+(?:\.[0-9]+)?)"

VOLTAGE_PATTERNS = (
    re.compile(r"(?:稳定在|稳定到|稳定于|保持在|保持|目标|设定为|设定|输出)\s*"
               + NUM + r"\s*(?:V|v|伏)"),
    re.compile(NUM + r"\s*(?:V|v|伏)(?:的)?(?:高压)?母线"),
    re.compile(NUM + r"\s*(?:V|v|伏)"),
)

OVERSHOOT_PATTERN = re.compile(r"(?:超调|过冲)[^0-9%]{0,10}" + NUM + r"\s*%?")

SS_ERR_PATTERN = re.compile(r"(?:稳态误差|静态误差|静差)[^0-9%]{0,10}" + NUM
                            + r"\s*%")

SETTLE_PATTERN = re.compile(r"(?:调节时间|稳定时间|响应时间|上升时间)[^0-9]{0,10}"
                            + NUM + r"\s*(ms|毫秒|MS|s|秒)")

PEAK_PATTERN = re.compile(r"(?:电流峰值|启动电流|冲击电流|峰值电流|iL\s*峰值)"
                          r"[^0-9]{0,10}" + NUM + r"\s*(A|a|安)")

BAND_PATTERN = re.compile(r"(?:±|正负|\+/-)\s*" + NUM + r"\s*%")

TOPOLOGY_WORDS = (
    ("双向", "bidirectional"), ("boost", "boost"), ("升压", "boost"),
    ("buck", "buck"), ("降压", "buck"), ("dcdc", "dcdc"), ("dc-dc", "dcdc"),
)


@dataclass
class GoalSpec:
    """一句话目标解析结果（全部为可执行数值；None = 未提到）。"""

    text: str = ""
    v_ref: float | None = None
    band_pct: float | None = None
    overshoot_pct_max: float | None = None
    ss_err_pct_max: float | None = None
    settle_max_s: float | None = None
    i_peak_max_a: float | None = None
    loop: str | None = None
    topology_hints: list = field(default_factory=list)
    notes: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "text": self.text,
            "v_ref": self.v_ref,
            "band_pct": self.band_pct,
            "overshoot_pct_max": self.overshoot_pct_max,
            "ss_err_pct_max": self.ss_err_pct_max,
            "settle_max_s": self.settle_max_s,
            "i_peak_max_a": self.i_peak_max_a,
            "loop": self.loop,
            "topology_hints": self.topology_hints,
            "notes": self.notes,
        }

    def summary(self) -> str:
        """一行摘要（写日志用）。"""

        parts = []

        if self.v_ref is not None:
            parts.append("Vref=%.4g V" % self.v_ref)
        if self.overshoot_pct_max is not None:
            parts.append("超调≤%.4g%%" % self.overshoot_pct_max)
        if self.ss_err_pct_max is not None:
            parts.append("稳态误差≤%.4g%%" % self.ss_err_pct_max)
        if self.settle_max_s is not None:
            parts.append("调节时间≤%.4g ms" % (self.settle_max_s * 1000.0))
        if self.i_peak_max_a is not None:
            parts.append("|iL|峰值≤%.4g A" % self.i_peak_max_a)
        if self.loop:
            parts.append("环路=%s" % self.loop)
        if self.topology_hints:
            parts.append("拓扑提示=%s" % "/".join(self.topology_hints))

        return "，".join(parts) or "（未解析到具体数值，全部沿用默认值）"


def _first_float(patterns, text: str):
    group = patterns if isinstance(patterns, (list, tuple)) else (patterns,)

    for pattern in group:
        match = pattern.search(text)

        if match:
            try:
                return float(match.group(1))

            except (TypeError, ValueError):
                continue

    return None



def parse_goal(text: str) -> GoalSpec:
    """把一句话目标解析成 GoalSpec（纯函数，不依赖 LLM / 文件）。"""

    spec = GoalSpec(text=(text or "").strip())
    raw = spec.text

    if not raw:
        spec.notes.append("目标描述为空，全部沿用默认目标")
        return spec

    spec.v_ref = _first_float(VOLTAGE_PATTERNS, raw)

    if spec.v_ref is not None and spec.v_ref <= 0.0:
        spec.notes.append("解析到的母线电压 %.4g V 不为正，已忽略" % spec.v_ref)
        spec.v_ref = None

    over = _first_float(OVERSHOOT_PATTERN, raw)

    if over is not None and 0.0 < over <= 100.0:
        spec.overshoot_pct_max = over
    elif over is not None:
        spec.notes.append("解析到的超调 %.4g%% 不在 (0,100]，已忽略" % over)

    ss = _first_float(SS_ERR_PATTERN, raw)

    if ss is not None and 0.0 < ss <= 100.0:
        spec.ss_err_pct_max = ss
    elif ss is not None:
        spec.notes.append("解析到的稳态误差 %.4g%% 不在 (0,100]，已忽略" % ss)

    settle = SETTLE_PATTERN.search(raw)

    if settle:
        value = float(settle.group(1))
        unit = settle.group(2)

        if unit in ("ms", "毫秒", "MS"):
            value /= 1000.0

        if value > 0.0:
            spec.settle_max_s = value
        else:
            spec.notes.append("解析到的调节时间不为正，已忽略")

    peak = PEAK_PATTERN.search(raw)

    if peak:
        value = float(peak.group(1))

        if value > 0.0:
            spec.i_peak_max_a = value
        else:
            spec.notes.append("解析到的电流峰值为零/负，已忽略")

    band = BAND_PATTERN.search(raw)

    if band:
        value = float(band.group(1))

        if 0.0 < value < 50.0:
            spec.band_pct = value

    if "双闭环" in raw or "电压环" in raw or "电流环" in raw:
        spec.loop = "双闭环"

    lowered = raw.lower()
    seen = []

    for word, tag in TOPOLOGY_WORDS:
        if word.lower() in lowered and tag not in seen:
            seen.append(tag)

    spec.topology_hints = seen

    if spec.v_ref is None:
        spec.notes.append("目标描述里没有母线电压数值：v_ref 沿用默认值，"
                          "如需修改请显式给出（例如“稳定在 60 V”）")

    return spec


def _main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m agent.optimizer.goal_parser",
        description="把一句自然语言控制目标解析成结构化目标（不调用 LLM）")
    parser.add_argument("goal", nargs="+", help="目标描述文本")
    args = parser.parse_args(argv)

    spec = parse_goal(" ".join(args.goal))
    print(json.dumps(spec.as_dict(), ensure_ascii=False, indent=1))
    print("摘要：" + spec.summary())
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:                                       # noqa: BLE001
            pass

    raise SystemExit(_main())
