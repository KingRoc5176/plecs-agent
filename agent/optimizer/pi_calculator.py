"""PI 理论计算模块（V4.1）：把 PI 初值设计固化进代码，不依赖 LLM / MCP / 仿真。

本模块是**纯函数**：只接收数值（SI 单位），只用 Python 做算术，不做任何网络调用，
也不读模型文件。参数从哪里来（PLECS 读取 / 用户输入 / 文件）由调用方负责，
本模块只负责「公式 + 单位 + 适用条件 + 检查 + 计算过程」。

一、电流内环（duty → 电感电流的平均模型一阶对象）

    对象：  iL(s)/d(s) = V_drive / (L s + r)
    设计：  用 PI 零点抵消电感极点（Ki/Kp = r/L），并把穿越频率设在 fc_i
        Kp_i = 2*pi*fc_i*L / V_drive
        Ki_i = Kp_i * r / L

    V_drive 是「占空比变化时，加在电感上的电压变化量」，取决于工作模式：
        buck / 低压侧被调      ： d 直接调制 Vin    → V_drive = Vin  （plant="vin"）
        boost / 升压到高压母线 ： d 调制 (1-d)Vout  → V_drive = Vout （plant="vout"）
    默认 plant="vin"（即任务书给出的 Kp = 2*pi*fc*L/Vin 形式）。
    工作模式与 plant 不一致时，检查项会给出警告，并同时算出另一种参考电压下的值，
    由调用方（Agent）决定采用哪一个 —— 本模块不替用户偷偷改公式。

二、电压外环（电流内环近似为单位增益时，母线电容 + 负载为一阶对象）

    对象：  Vout(s)/iRef(s) = R / (1 + R C s)
    设计：  零点抵消负载极点（Ki/Kp = 1/(R C)），穿越频率 fc_v
        Kp_v = 2*pi*fc_v*C
        Ki_v = Kp_v / (R*C)

三、使用约束（模块内逐条检查，critical 项不通过就不该写进模型）

    - fc_i <= fsw/10；fc_v <= fc_i/5（内外环带宽必须分离）
    - 电流环零点 r/(2πL) 远低于 fc_i；电压环零点 1/(2πRC) 低于 fc_v
    - 升压工作点：0 < D = 1 - Vin/Vout < 1，且右半平面零点
      f_RHP = R(1-D)²/(2πL) 必须显著高于 fc_i（本模块要求 >= 2 fc_i）
    - 所有输入必须是正的有限 SI 数值；量级明显像单位写错时给出警告

四、适用条件（明确写出来，避免把一套公式套到所有拓扑上）

    见 PIResult.apply_conditions；核心是：CCM 平均模型、忽略开关纹波与死区、
    电流内环带宽远低于开关频率、负载近似阻性、控制器无限幅时整定值只是初值。

本模块不做「最优参数搜索」：理论值只是初值，最终参数由真实仿真反馈决定。
"""

from __future__ import annotations

import argparse
import math
import sys
from dataclasses import dataclass, field


class PIFormulaError(ValueError):
    """输入不满足公式的前提（参数缺失 / 单位明显错误 / 零值 / 不合理量级）。"""


# ---------------------------------------------------------------------------
# 输入量程与单位（SI）
# ---------------------------------------------------------------------------

# name -> (最小值, 最大值, 单位, 中文名)
RANGES = {
    "L_h": (1.0e-7, 1.0e0, "H", "电感量 L"),
    "r_ohm": (0.0, 1.0e1, "Ω", "电感等效串联电阻 r"),
    "C_f": (1.0e-9, 1.0e0, "F", "被调母线电容 C"),
    "R_ohm": (1.0e-3, 1.0e6, "Ω", "负载等效电阻 R"),
    "v_in_v": (1.0e-3, 1.0e4, "V", "电流环输入侧电压 Vin"),
    "f_sw_hz": (1.0e2, 1.0e7, "Hz", "开关频率 fsw"),
}

# 量级可疑（仍在量程内）时的提示：帮用户抓单位笔误，但不直接拒绝计算
UNIT_HINTS = {
    "L_h": (1.0e-2, "L=%.6g H 偏大（>10 mH）；若实际是 µH，请按 220e-6 这样的 SI 值输入"),
    "C_f": (1.0e-1, "C=%.6g F 偏大（>100 mF）；若实际是 µF，请按 470e-6 这样的 SI 值输入"),
    "r_ohm": (1.0e-1, "r=%.6g Ω 偏大（>100 mΩ）；请确认这是电感 ESR 而不是负载电阻"),
}

CURRENT_LOOP_PLANTS = {
    "vin": {
        "symbol": "Vin",
        "label": "buck/降压侧（d 调制输入电压，V_drive = Vin）",
        "profile": "buck_like",
        "note": "d 直接改变加在电感上的输入电压：V_drive = Vin。"
                "任务书给出的默认形式（Kp = 2πfc·L/Vin）。",
    },
    "vout": {
        "symbol": "Vout",
        "label": "boost/升压侧（d 调制输出电压，V_drive = Vout）",
        "profile": "boost_ccm",
        "note": "升压 CCM 中 ∂iL/∂d = Vout/L（电感工作在 Vin 与 Vin-Vout 之间），"
                "因此 V_drive = Vout；用 Vin 会低估环增益 Vout/Vin 倍。",
    },
}

FORMULA_CURRENT = "Kp_i = 2*pi*fc_i*L/%s ； Ki_i = Kp_i*r/L"
FORMULA_VOLTAGE = "Kp_v = 2*pi*fc_v*C ； Ki_v = Kp_v/(R*C)"

APPLY_CONDITIONS = {
    "shared": [
        "平均模型（CCM）小信号近似：未计入开关纹波、死区、导通压降、采样与调制延时",
        "PI 无限幅 / 无抗积分饱和时，理论值只保证小信号带宽，不保证大信号启动行为",
        "两个环按「内环远快于外环」解耦设计，忽略两环动态耦合",
    ],
    "current": [
        "电感电流连续（CCM），且一个开关周期内电流近似线性变化",
        "电流环穿越频率 fc_i 远低于开关频率（本模块要求 fc_i ≤ fsw/10）",
        "占空比未长时间饱和（饱和后 PI 失去调节能力，等效开环）",
    ],
    "voltage": [
        "被调母线可近似为「电容 + 阻性负载」的一阶对象（负载近似恒阻）",
        "电流内环带宽远高于电压环（本模块要求 fc_v ≤ fc_i/5），可近似为单位增益",
        "母线电压的右半平面零点（升压 RHP 零点）远高于电压环穿越频率",
    ],
}



def _finite(name: str, value) -> float:
    """把输入转成有限 float，并给出**带单位**的报错。"""

    if value is None:
        raise PIFormulaError("缺少参数 %s，无法计算 PI 初值" % name)

    try:
        number = float(value)

    except (TypeError, ValueError) as exc:
        raise PIFormulaError("参数 %s=%r 不是数值（需要 SI 单位的数字）"
                             % (name, value)) from exc

    if not math.isfinite(number):
        raise PIFormulaError("参数 %s=%r 不是有限数" % (name, value))

    return number


def _sig(value: float, digits: int = 6) -> float:
    """按有效数字取整，避免把超长尾数写进 PLECS 的 PI 参数。"""

    if not math.isfinite(value) or value == 0.0:
        return value

    return float("%.*g" % (digits, value))


# ---------------------------------------------------------------------------
# 输入与被控对象
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class CircuitParams:
    """参与理论计算的 SI 数值（单位写进字段名，避免「220 是 µH 还是 mH」的歧义）。"""

    L_h: float
    r_ohm: float
    C_f: float
    R_ohm: float
    v_in_v: float
    f_sw_hz: float
    v_out_v: float | None = None

    def validate(self) -> list:
        """返回警告列表；结构性错误直接抛 PIFormulaError。"""

        warnings = []

        for name, (low, high, unit, label) in RANGES.items():
            value = _finite(label, getattr(self, name))

            if name == "r_ohm" and value <= 0.0:
                raise PIFormulaError(
                    "%s=%g %s 不为正：Ki = Kp*r/L 会退化为 0（PI 变纯 P）。"
                    "请给出电感 ESR 的真实值（可用 --r 指定）"
                    % (label, value, unit))

            if value < low or value > high:
                raise PIFormulaError(
                    "%s=%g 超出合理量程 [%g, %g] %s：请确认单位（内部一律用 SI）"
                    % (label, value, low, high, unit))

            hint = UNIT_HINTS.get(name)

            if hint and value > hint[0]:
                warnings.append(hint[1] % value)

        if self.v_out_v is not None:
            v_out = _finite("v_out_v", self.v_out_v)

            if v_out <= 0.0:
                raise PIFormulaError("输出电压 Vout=%g V 不为正" % v_out)

        return warnings

    def as_dict(self) -> dict:
        return {
            "L_h": self.L_h, "r_ohm": self.r_ohm, "C_f": self.C_f,
            "R_ohm": self.R_ohm, "v_in_v": self.v_in_v,
            "f_sw_hz": self.f_sw_hz, "v_out_v": self.v_out_v,
        }


@dataclass
class PIResult:
    """一次理论计算的全部结果（数值 + 公式 + 单位 + 来源 + 适用条件 + 检查）。"""

    fc_i: float
    fc_v: float
    kp_i: float
    ki_i: float
    kp_v: float
    ki_v: float
    plant: str
    drive_voltage_v: float
    formulas: dict
    steps: list
    derived: dict
    checks: list
    apply_conditions: dict
    units: dict
    circuit: dict = field(default_factory=dict)
    provenance: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    alternate: dict | None = None

    # ---- 兼容 V4.0 的 Design 属性名 ----
    @property
    def fc_i_hz(self) -> float:
        return self.fc_i

    @property
    def fc_v_hz(self) -> float:
        return self.fc_v

    def params(self):
        """转成 `ParamSet`（延迟导入，保持本模块不反向依赖整定流程）。"""

        from ..tuning.params import ParamSet

        return ParamSet(self.kp_v, self.ki_v, self.kp_i, self.ki_i)

    def critical_ok(self) -> bool:
        return all(item["ok"] for item in self.checks if item.get("critical"))

    def failed(self) -> list:
        return [item for item in self.checks if not item["ok"]]

    def to_dict(self) -> dict:
        return {
            "design_params": {
                "voltage": {"kp": self.kp_v, "ki": self.ki_v},
                "current": {"kp": self.kp_i, "ki": self.ki_i},
            },
            "crossover_hz": {"current": self.fc_i, "voltage": self.fc_v},
            "plant": self.plant,
            "drive_voltage_v": self.drive_voltage_v,
            "formulas": self.formulas,
            "steps": self.steps,
            "derived": self.derived,
            "checks": self.checks,
            "apply_conditions": self.apply_conditions,
            "units": self.units,
            "circuit": self.circuit,
            "provenance": self.provenance,
            "warnings": self.warnings,
            "alternate": self.alternate,
            "critical_ok": self.critical_ok(),
        }

    def digest(self) -> dict:
        """给 LLM 的精简版：结论 + 关键判据 + 适用条件。"""

        return {
            "params": {
                "voltage": {"kp": self.kp_v, "ki": self.ki_v},
                "current": {"kp": self.kp_i, "ki": self.ki_i},
            },
            "crossover_hz": {"current": self.fc_i, "voltage": self.fc_v},
            "plant": self.plant,
            "drive_voltage_v": self.drive_voltage_v,
            "circuit": {k: self.circuit.get(k) for k in
                        ("L_h", "r_ohm", "C_f", "R_ohm", "v_in_v", "v_out_v",
                         "f_sw_hz")},
            "derived": self.derived,
            "failed_checks": [c["name"] for c in self.failed()],
            "warnings": self.warnings,
            "note": "理论值只是小信号设计初值，不是最优解；后续参数由真实仿真数据决定",
        }


# ---------------------------------------------------------------------------
# 主计算
# ---------------------------------------------------------------------------

def compute_pi(circuit: CircuitParams, *, fc_i_hz: float = 1000.0,
               fc_v_hz: float = 100.0, plant: str = "vin",
               i_l_measured_a: float | None = None,
               provenance: dict | None = None) -> PIResult:
    """由 SI 电路参数算出两组 PI 参数（含检查、来源、适用条件）。

    circuit        : CircuitParams（内部一律 SI）
    fc_i_hz/fc_v_hz: 设计穿越频率（可配置，不写死）
    plant          : "vin" 或 "vout"，决定电流环公式里的参考电压
    i_l_measured_a : 实测稳态电感电流（用于量级合理性检查，可为 None）
    provenance     : {参数名: 来源说明}，原样保留到结果里（可审计）
    """

    warnings = list(circuit.validate())

    if plant not in CURRENT_LOOP_PLANTS:
        raise PIFormulaError("未知的电流环对象类型 plant=%r（可选：%s）"
                             % (plant, "/".join(sorted(CURRENT_LOOP_PLANTS))))

    fc_i = _finite("fc_i_hz", fc_i_hz)
    fc_v = _finite("fc_v_hz", fc_v_hz)

    if fc_i <= 0.0 or fc_v <= 0.0:
        raise PIFormulaError("穿越频率必须为正：fc_i=%g Hz，fc_v=%g Hz"
                             % (fc_i, fc_v))

    v_in = circuit.v_in_v
    v_out = circuit.v_out_v
    v_drive = v_in if plant == "vin" else v_out

    if v_drive is None or v_drive <= 0.0:
        raise PIFormulaError(
            "plant=%r 需要 Vout 作为电流环参考电压，但当前没有可用的母线电压实测值"
            % plant)

    kp_i = 2.0 * math.pi * fc_i * circuit.L_h / v_drive
    ki_i = kp_i * circuit.r_ohm / circuit.L_h
    kp_v = 2.0 * math.pi * fc_v * circuit.C_f
    ki_v = kp_v / (circuit.R_ohm * circuit.C_f)

    kp_i, ki_i = _sig(kp_i), _sig(ki_i)
    kp_v, ki_v = _sig(kp_v), _sig(ki_v)

    for name, value in (("Kp_i", kp_i), ("Ki_i", ki_i),
                        ("Kp_v", kp_v), ("Ki_v", ki_v)):
        if not math.isfinite(value) or value <= 0.0:
            raise PIFormulaError("%s 计算结果不是正的有限数：%r" % (name, value))

    fz_i = circuit.r_ohm / (2.0 * math.pi * circuit.L_h)
    fz_v = 1.0 / (2.0 * math.pi * circuit.R_ohm * circuit.C_f)

    duty = None
    f_rhp = None

    if v_out is not None and v_out > 0.0:
        duty = 1.0 - v_in / v_out

        if 0.0 < duty < 1.0:
            f_rhp = (circuit.R_ohm * (1.0 - duty) ** 2
                     / (2.0 * math.pi * circuit.L_h))

    mode = ("boost_ccm" if (v_out is not None and v_out > v_in) else
            ("buck_like" if v_out is not None else "unknown"))

    symbols = CURRENT_LOOP_PLANTS[plant]
    formulas = {"current": FORMULA_CURRENT % symbols["symbol"],
                "voltage": FORMULA_VOLTAGE}

    steps = [
        "输入（SI 单位）：L=%.6g H，r=%.6g Ω，C=%.6g F，R=%.6g Ω，"
        "Vin=%.6g V，fsw=%.6g Hz，Vout=%s"
        % (circuit.L_h, circuit.r_ohm, circuit.C_f, circuit.R_ohm,
           circuit.v_in_v, circuit.f_sw_hz,
           "未知" if v_out is None else "%.6g V" % v_out),
        "电流环参考电压 V_drive=%s=%.6g V（plant=%s：%s）"
        % (symbols["symbol"], v_drive, plant, symbols["label"]),
        "设计穿越频率：fc_i=%.6g Hz，fc_v=%.6g Hz（fc_i/fc_v=%.2f，fc_i/fsw=%.4f）"
        % (fc_i, fc_v, fc_i / fc_v, fc_i / circuit.f_sw_hz),
        "电流内环：Kp_i = 2π×%.6g×%.6g/%.6g = %.6g"
        % (fc_i, circuit.L_h, v_drive, kp_i),
        "          Ki_i = Kp_i×r/L = %.6g×%.6g/%.6g = %.6g"
        % (kp_i, circuit.r_ohm, circuit.L_h, ki_i),
        "电压外环：Kp_v = 2π×%.6g×%.6g = %.6g" % (fc_v, circuit.C_f, kp_v),
        "          Ki_v = Kp_v/(R×C) = %.6g/(%.6g×%.6g) = %.6g"
        % (kp_v, circuit.R_ohm, circuit.C_f, ki_v),
    ]

    derived = {
        "operation_mode": mode,
        "drive_voltage_v": _sig(v_drive),
        "current_zero_hz": _sig(fz_i),
        "voltage_zero_hz": _sig(fz_v),
        "duty_estimate": None if duty is None else _sig(duty),
        "boost_rhp_zero_hz": None if f_rhp is None else _sig(f_rhp),
        "current_bw_over_fsw": _sig(fc_i / circuit.f_sw_hz),
        "voltage_over_current_bw": _sig(fc_v / fc_i),
        "current_zero_over_fc": _sig(fz_i / fc_i),
        "voltage_zero_over_fc": _sig(fz_v / fc_v),
        "voltage_kp_full_error_current_a": _sig(kp_v * (v_out or v_in)),
        "i_l_measured_a": i_l_measured_a,
    }

    checks = [{
        "name": "电流环带宽远低于开关频率（fc_i ≤ fsw/10）",
        "ok": fc_i <= circuit.f_sw_hz / 10.0,
        "critical": True,
        "detail": "fc_i=%.6g Hz，fsw/10=%.6g Hz（fc_i/fsw=%.4f）"
                  % (fc_i, circuit.f_sw_hz / 10.0, fc_i / circuit.f_sw_hz),
    }, {
        "name": "电压环带宽不高于电流环的 1/5（fc_v ≤ fc_i/5）",
        "ok": fc_v <= fc_i / 5.0,
        "critical": True,
        "detail": "fc_v=%.6g Hz，fc_i/5=%.6g Hz（fc_v/fc_i=%.4f）"
                  % (fc_v, fc_i / 5.0, fc_v / fc_i),
    }, {
        "name": "电流环零点远低于穿越频率（r/(2πL) ≤ fc_i/5）",
        "ok": fz_i <= fc_i / 5.0,
        "critical": False,
        "detail": "fz_i=%.4g Hz，fc_i/5=%.4g Hz" % (fz_i, fc_i / 5.0),
    }, {
        "name": "电压环零点低于穿越频率（1/(2πRC) ≤ fc_v/2）",
        "ok": fz_v <= fc_v / 2.0,
        "critical": False,
        "detail": "fz_v=%.4g Hz，fc_v/2=%.4g Hz" % (fz_v, fc_v / 2.0),
    }]

    if duty is None:
        checks.append({
            "name": "升压工作点与右半平面零点检查",
            "ok": True,
            "critical": False,
            "detail": "缺少实测母线电压，跳过该项（无法判断工作模式）",
        })

    else:
        checks.append({
            "name": "占空比落在 (0,1) 且右半平面零点高于 2×fc_i",
            "ok": (0.0 < duty < 1.0 and f_rhp is not None
                   and f_rhp >= 2.0 * fc_i),
            "critical": True,
            "detail": "D=1-Vin/Vout=%.4f，f_RHP=R(1-D)²/(2πL)=%.4g Hz，"
                      "2×fc_i=%.4g Hz"
                      % (duty, f_rhp if f_rhp else float("nan"), 2.0 * fc_i),
        })

        expected_plant = "vout" if mode == "boost_ccm" else "vin"
        expected_v = v_out if expected_plant == "vout" else v_in

        if plant != expected_plant and expected_v:
            warnings.append(
                "工作模式判为 %s，而电流环公式用的是 V_drive=%s；按 ∂iL/∂d 应使用 %s。"
                "两者相差 %.3f 倍：若仿真显示电流环增益偏%s，可按该比值修正，"
                "或用 plant=%s 重算"
                % (mode, symbols["symbol"],
                   CURRENT_LOOP_PLANTS[expected_plant]["symbol"],
                   v_drive / expected_v,
                   "大" if v_drive < expected_v else "小",
                   expected_plant))

    if i_l_measured_a:
        checks.append({
            "name": "电压环满量程误差电流量级合理（≤5×实测稳态 iL）",
            "ok": kp_v * max(v_out or 0.0, 0.0) <= 5.0 * abs(i_l_measured_a),
            "critical": False,
            "detail": "Kp_v×Vout=%.3f A，实测 |iL|=%.3f A"
                      % (kp_v * max(v_out or 0.0, 0.0), abs(i_l_measured_a)),
        })

    checks.append({
        "name": "两个 PI 参数都是有限正值",
        "ok": all(math.isfinite(x) and x > 0.0
                  for x in (kp_i, ki_i, kp_v, ki_v)),
        "critical": True,
        "detail": "Kp_i=%.6g，Ki_i=%.6g，Kp_v=%.6g，Ki_v=%.6g"
                  % (kp_i, ki_i, kp_v, ki_v),
    })

    warnings.append("公式基于平均模型小信号近似：未计入开关纹波、死区、导通压降"
                    "与两环耦合，理论值只作初值")
    warnings.append("若两个 PI 为 up_limit=inf / low_limit=-inf / aw_method=none，"
                    "理论值不保证饱和与抗积分饱和行为")

    alternate = None

    if v_out is not None and v_out > 0.0:
        other = "vout" if plant == "vin" else "vin"
        other_v = v_out if other == "vout" else v_in

        if other_v and other_v > 0.0 and other_v != v_drive:
            other_kp_i = 2.0 * math.pi * fc_i * circuit.L_h / other_v

            alternate = {
                "plant": other,
                "drive_voltage_v": _sig(other_v),
                "current": {
                    "kp": _sig(other_kp_i),
                    "ki": _sig(other_kp_i * circuit.r_ohm / circuit.L_h),
                },
                "note": "仅作对照：若按 %s 参考电压（%s）设计电流环，Kp_i 应为此值"
                        "（与本次结果相差 %.3f 倍）"
                        % (CURRENT_LOOP_PLANTS[other]["symbol"],
                           CURRENT_LOOP_PLANTS[other]["label"],
                           v_drive / other_v),
            }

    return PIResult(
        fc_i=fc_i, fc_v=fc_v, kp_i=kp_i, ki_i=ki_i, kp_v=kp_v, ki_v=ki_v,
        plant=plant, drive_voltage_v=_sig(v_drive),
        formulas=formulas, steps=steps, derived=derived, checks=checks,
        apply_conditions={
            "shared": list(APPLY_CONDITIONS["shared"]),
            "current": list(APPLY_CONDITIONS["current"]),
            "voltage": list(APPLY_CONDITIONS["voltage"]),
            "plant": symbols["note"],
        },
        units={"L": "H", "r": "Ω", "C": "F", "R": "Ω", "Vin": "V", "Vout": "V",
               "fsw": "Hz", "fc_i": "Hz", "fc_v": "Hz",
               "Kp_i": "A/V", "Ki_i": "A/(V·s)", "Kp_v": "A/V", "Ki_v": "A/(V·s)"},
        circuit=circuit.as_dict(),
        provenance=dict(provenance or {}),
        warnings=warnings,
        alternate=alternate,
    )


def design_from_numbers(*, L: float, r: float, C: float, R: float,
                        v_in: float, f_sw: float, fc_i: float, fc_v: float,
                        v_out: float | None = None,
                        i_l_measured: float | None = None,
                        plant: str = "vin",
                        circuit: dict | None = None,
                        warnings: list | None = None) -> PIResult:
    """V4.0 兼容签名（参数名保持不变），内部转成 SI 结构体再计算。"""

    params = CircuitParams(L_h=L, r_ohm=r, C_f=C, R_ohm=R, v_in_v=v_in,
                           f_sw_hz=f_sw, v_out_v=v_out)
    result = compute_pi(params, fc_i_hz=fc_i, fc_v_hz=fc_v, plant=plant,
                        i_l_measured_a=i_l_measured)

    if warnings:
        result.warnings = list(warnings) + result.warnings

    if circuit:
        merged = dict(circuit)
        merged.update({k: v for k, v in result.circuit.items()
                       if k not in merged})
        result.circuit = merged

    return result


# ---------------------------------------------------------------------------
# 文本渲染（日志 / 摘要 / CLI）
# ---------------------------------------------------------------------------

def render_result(result: PIResult) -> list:
    """完整报告（公式、过程、单位、来源、适用条件、检查）。"""

    lines = ["公式（电流内环）：%s" % result.formulas["current"],
             "公式（电压外环）：%s" % result.formulas["voltage"],
             "单位：%s" % "，".join("%s[%s]" % (k, v)
                                   for k, v in sorted(result.units.items()))]

    if result.provenance:
        lines.append("参数来源：%s" % "；".join(
            "%s=%s" % (k, v) for k, v in sorted(result.provenance.items())))

    lines.extend("  " + step for step in result.steps)
    lines.append("导出量：%s" % "，".join(
        "%s=%s" % (k, v) for k, v in sorted(result.derived.items())
        if v is not None))

    lines.append("适用条件：")

    for key in ("shared", "current", "voltage"):
        for item in result.apply_conditions.get(key, []):
            lines.append("  - " + item)

    lines.append("  - 电流环对象：" + result.apply_conditions.get("plant", ""))

    for item in result.checks:
        lines.append("  [%s] %s → %s"
                     % ("通过" if item["ok"] else "不满足",
                        item["name"], item["detail"]))

    for note in result.warnings:
        lines.append("  [注意] " + note)

    if result.alternate:
        lines.append("  [对照] " + result.alternate["note"])

    return lines


# ---------------------------------------------------------------------------
# 独立 CLI：不连 PLECS、不调 LLM，只验证公式
# ---------------------------------------------------------------------------

def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m agent.optimizer.pi_calculator",
        description="PI 理论计算（纯公式，SI 单位）：输入电路参数 → 两组 PI 初值")

    parser.add_argument("--L", type=float, required=True, help="电感量（H）")
    parser.add_argument("--r", type=float, default=0.02,
                        help="电感等效串联电阻（Ω，默认 0.02）")
    parser.add_argument("--C", type=float, required=True, help="母线电容（F）")
    parser.add_argument("--R", type=float, required=True, help="负载等效电阻（Ω）")
    parser.add_argument("--vin", type=float, required=True,
                        help="电流环输入侧电压（V）")
    parser.add_argument("--vout", type=float, default=None,
                        help="被调母线电压（V）；给出后可判断工作模式与 RHP 零点")
    parser.add_argument("--fsw", type=float, default=20000.0,
                        help="开关频率（Hz，默认 20000）")
    parser.add_argument("--fc-i", type=float, default=1000.0,
                        help="电流环穿越频率（Hz，默认 1000）")
    parser.add_argument("--fc-v", type=float, default=100.0,
                        help="电压环穿越频率（Hz，默认 100）")
    parser.add_argument("--plant", choices=sorted(CURRENT_LOOP_PLANTS),
                        default="vin",
                        help="电流环参考电压：vin（默认）/ vout（升压 CCM）")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    return parser


def main(argv=None) -> int:
    args = _parser().parse_args(argv)

    circuit = CircuitParams(L_h=args.L, r_ohm=args.r, C_f=args.C, R_ohm=args.R,
                            v_in_v=args.vin, f_sw_hz=args.fsw,
                            v_out_v=args.vout)

    try:
        result = compute_pi(circuit, fc_i_hz=args.fc_i, fc_v_hz=args.fc_v,
                            plant=args.plant)

    except PIFormulaError as exc:
        print("[公式不适用] %s" % exc, file=sys.stderr)
        return 2

    if args.json:
        import json
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=1))
    else:
        for line in render_result(result):
            print(line)

        print("")
        print("结论：%s" % ("公式适用（critical 检查全部通过）"
                            if result.critical_ok()
                            else "存在不满足的关键条件，不应写入模型"))
        print("理论初值：电压环 Kp=%.6g/Ki=%.6g ｜ 电流环 Kp=%.6g/Ki=%.6g"
              % (result.kp_v, result.ki_v, result.kp_i, result.ki_i))

    return 0 if result.critical_ok() else 3


if __name__ == "__main__":
    raise SystemExit(main())

