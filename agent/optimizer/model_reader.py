"""从 PLECS 模型读取理论计算所需的电路参数（V4.1）。

职责边界：
    - 本模块**只读**：通过 MCP get_component 读元件参数 + 读最近一次真实仿真的
      稳态工作点；不写入、不保存模型。
    - 读到的数值统一转成 SI 单位后交给 pi_calculator（纯公式模块）计算。
    - 每个参数都带来源说明（元件路径 + 参数名 + 原始值），便于审计与报告。
    - 读不到 / 明显不合理时抛 TheoryError，并把「需要用户确认什么」写进消息，
      不做任何猜测填充。
    - 除 RLC 参数外，还记录**母线外部电源支路**（外部源 + 串联电阻 → 母线）。
      这条支路不是 RLC 参数，只读 RLC 时会被整个漏掉，但它一直挂在该模型母线上
      （V4.2 §3.1 用对照实验实测确认），会影响母线小信号对象的判读。

元件名可用 TunerSettings.theory_components 覆盖（不同模型命名不同）。
"""

from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .pi_calculator import CircuitParams, PIFormulaError


# 兼容 V4.0 的名字：理论整定失败与「公式前提不成立」是同一类错误，
# 因此这里直接用同一个异常类型（`except TheoryError` 能捕获 pi_calculator 抛的错）。
TheoryError = PIFormulaError


# 模型内元件名（可覆盖）
DEFAULT_COMPONENTS = {
    "inductor": "L1",               # 电感
    "inductor_esr": "R2",           # 电感等效串联电阻
    "cap_bus": "C1",                # 被调母线电容
    "cap_input": "C2",              # 输入侧滤波电容（仅记录）
    "load": "R4",                   # 负载电阻（被调母线上的等效负载）
    "load_alt": "R5",               # 备用负载（仅记录；本模型里它其实是「外部源串联电阻」）
    "carrier": "Triangular Wave",   # 载波，用于读取开关频率
}

# 各元件里代表“数值”的参数名（按顺序尝试）
PARAM_KEYS = {
    "inductor": ("L",),
    "inductor_esr": ("R",),
    "cap_bus": ("C",),
    "cap_input": ("C",),
    "load": ("R",),
    "load_alt": ("R",),
    "carrier": ("f", "Frequency", "freq"),
}

# 通道映射（与 V3.x/V4.0 一致，来自模型 Tag）
CH_INDUCTOR = 0     # iL
CH_BUS = 1          # VHV（被调母线）
CH_INPUT = 2        # 低压侧 Vl（电流环输入侧）

# ---------------------------------------------------------------------------
# 母线外部电源支路（不是 RLC 参数，单独识别）
#
# 该模型的母线上常接一条「外部源(Step) → 串联电阻(R5) → 母线」支路：
#   Step → V(VoltageSource) → S2 → net6 → R5 → net2(母线，与 C1/R4/Vm2 同节点)，
#   S4 跨接在 net6 与 net2 之间（可旁路 R5）。
# V4.2 §3.1 用对照实验（Step 60→70 V）实测确认该支路导电在网：外部源电流
# 2.0032 A 正好覆盖负载 119.9 W，而变换器电感电流稳态均值仅 -0.0031 A。
# 因此这里把它作为**事实**记录，而不是靠元件名字猜测。
# ---------------------------------------------------------------------------

_PROJECT_ROOT = Path(__file__).resolve().parents[2]

AUX_DEFAULTS = {
    "aux_source": "Step",           # 母线外部电源（Step：Time 之后输出 After）
    "aux_series_resistor": "R5",    # 与外电源串联的电阻
    "aux_switches": ("S2", "S4"),   # 该支路上的手动开关（状态决定支路是否在网）
    "aux_bus_anchor": "C1",         # 母线锚点元件（cap_bus），用于判定该节点确为母线
}

# 外部电源里代表“电压值”的参数名（按顺序尝试）
AUX_VALUE_KEYS = ("After", "Value", "Amplitude", "V")

# 连接关系 / 支路状态的证据文件（已存在的产物，只读引用，不重新仿真）
AUX_DEFAULT_NETLIST = _PROJECT_ROOT / "agent" / "logs" / "v42_netlist.txt"
AUX_DEFAULT_CHECK = (_PROJECT_ROOT / "results" / "v42_generalization"
                     / "v42_C_buck_charge" / "aux_branch_check.json")

# 网表还原文件的两类行：元件行 / 电气节点行
NET_LINE_RE = re.compile(r"^\s*(net\d+)\s*\((\d+)\s*端子\):\s*(.+?)\s*$")
PART_LINE_RE = re.compile(r"^\s{2}(\S.*?)\s{2,}(\w+)\s+(\{.*\})\s*$")
DISK_SWITCH_RE = (r'Name\s+"%s".{0,400}?Variable\s+"s"\s*\r?\n\s*Value\s+"([^"]*)"')


@dataclass
class OperatingPoint:
    """最近一次真实仿真的稳态工作点（用来取 Vin 与交叉校验负载）。"""

    v_in: float
    v_out: float
    i_l: float
    run_id: str | None = None
    source: str = ""
    r_equivalent: float | None = None


@dataclass
class AuxSourceBranch:
    """母线外部电源支路（外部源 + 串联电阻 → 母线）的只读记录。

    这条支路不属于 RLC 参数，但确实并接在被调母线上（V4.2 §3.1 实测确认），
    因此单独成字段，避免「只读 RLC」时把整条支路漏掉。每个非空字段都能追溯到
    证据：`evidence` 里记录参数来源、连接来源（网表还原文件中的节点行）与
    支路状态的实测来源（对照实验记录）。
    """

    source: str                                 # 外部电源元件名，如 "Step"
    source_type: str = ""                       # 元件类型，如 "Step"
    v_before: float | None = None               # 阶跃前的电压（Step.Before）
    v_after: float | None = None                # 阶跃后的电压（Step.After）= 稳态支路电压
    t_step: float | None = None                 # 阶跃时刻（Step.Time）
    series_resistor: str = ""                   # 串联电阻元件名，如 "R5"
    series_resistance: float | None = None      # 串联电阻值（Ω）
    bus_node: str | None = None                 # 该支路所连的母线节点名（网表还原）
    bus_members: list = field(default_factory=list)   # 母线节点上的全部端子（连接证据）
    bus_anchor: str = ""                        # 用哪个元件确认该节点就是被调母线
    far_node: str | None = None                 # 串联电阻另一侧的节点（源侧）
    switches: dict = field(default_factory=dict)          # {开关名: 内存中的 s 值}
    switch_states_on_disk: dict = field(default_factory=dict)  # {开关名: .plecs 保存的 s 值}
    state: str = "unknown"                      # connected / unknown
    evidence: dict = field(default_factory=dict)  # {参数/连接/开关/状态: 证据文本}
    warnings: list = field(default_factory=list)

    @property
    def v_dc(self) -> float | None:
        """支路等效直流电压：Step.Time 之后的稳态值（即 After）。"""

        return self.v_after

    def as_dict(self) -> dict:
        return {
            "source": self.source,
            "source_type": self.source_type,
            "v_before": self.v_before,
            "v_after": self.v_after,
            "v_dc": self.v_dc,
            "t_step": self.t_step,
            "series_resistor": self.series_resistor,
            "series_resistance": self.series_resistance,
            "bus_node": self.bus_node,
            "bus_members": self.bus_members,
            "bus_anchor": self.bus_anchor,
            "far_node": self.far_node,
            "switches": self.switches,
            "switch_states_on_disk": self.switch_states_on_disk,
            "state": self.state,
            "evidence": self.evidence,
            "warnings": self.warnings,
        }

    def render(self) -> list:
        """逐行文本（写日志 / 摘要用），每行都带证据来源。"""

        def _fmt(value, unit=""):
            return "未读到" if value is None else ("%g%s" % (value, unit))

        lines = [
            "母线外部电源支路：%s(%s) %s 串联 %s = %s → 母线节点 %s；支路状态 %s"
            % (self.source, self.source_type or "类型未知",
               _fmt(self.v_after, " V"), self.series_resistor,
               _fmt(self.series_resistance, " Ω"),
               self.bus_node or "未确认", self.state),
        ]

        if self.bus_members:
            lines.append("  母线节点成员（连接证据）：%s" % ", ".join(self.bus_members))

        for key in ("参数", "连接", "开关", "状态"):
            if self.evidence.get(key):
                lines.append("  %s证据：%s" % (key, self.evidence[key]))

        return lines


@dataclass
class Circuit:
    """参与理论计算的电路参数（全部来自 PLECS 读取或真实仿真）。"""

    L: float
    r: float
    C: float
    R: float
    f_sw: float
    v_in: float
    v_out: float | None = None
    op: OperatingPoint | None = None
    extras: dict = field(default_factory=dict)
    sources: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    aux_branch: AuxSourceBranch | None = None

    def to_params(self) -> CircuitParams:
        """转成纯数值结构体（SI），交给 pi_calculator 计算。"""

        return CircuitParams(L_h=self.L, r_ohm=self.r, C_f=self.C,
                             R_ohm=self.R, v_in_v=self.v_in,
                             f_sw_hz=self.f_sw, v_out_v=self.v_out)

    def topology(self) -> dict:
        """判定工作模式（升压/降压）与依据，供公式适用性说明使用。"""

        if self.v_out is None or self.v_out <= 0.0:
            return {"mode": "unknown", "basis": "缺少实测母线电压，无法判断",
                    "ratio": None}

        ratio = self.v_out / self.v_in if self.v_in > 0 else None

        if self.v_out > self.v_in * 1.02:
            mode = "boost_ccm"

        elif self.v_out < self.v_in * 0.98:
            mode = "buck_like"

        else:
            mode = "unity"

        return {
            "mode": mode,
            "basis": ("实测 Vout=%.4g V 与 Vin=%.4g V（比值 %s）"
                      % (self.v_out, self.v_in,
                         "-" if ratio is None else "%.4g" % ratio)),
            "ratio": None if ratio is None else round(ratio, 6),
        }

    def as_dict(self) -> dict:
        return {
            "L_h": self.L,
            "r_ohm": self.r,
            "C_f": self.C,
            "R_ohm": self.R,
            "f_sw_hz": self.f_sw,
            "v_in_v": self.v_in,
            "v_out_v": self.v_out,
            "extras": self.extras,
            "sources": self.sources,
            "warnings": self.warnings,
            "topology": self.topology(),
            "aux_branch": (None if self.aux_branch is None
                           else self.aux_branch.as_dict()),
            "operating_point": (None if self.op is None else {
                "v_in": self.op.v_in,
                "v_out": self.op.v_out,
                "i_l": self.op.i_l,
                "r_equivalent": self.op.r_equivalent,
                "run_id": self.op.run_id,
                "source": self.op.source,
            }),
        }


# ---------------------------------------------------------------------------
# 工作点（来自真实仿真记录）
# ---------------------------------------------------------------------------

def _tail_mean(samples, tail: int) -> float:
    if not samples:
        return 0.0

    chunk = samples[-min(int(tail), len(samples)):]

    return sum(chunk) / float(len(chunk))


def _values_from_arrays_file(path: Path) -> list:
    """V8.0 落盘格式：time/values 已从 json 移到同名 .npz，json 里 values 为空。

    这里按需把通道数组读回来，让「取工作点」对两种落盘格式都成立
    （V8.0 起 simulate_model 默认把数组写进 .npz，只留元数据在 json）。
    读不到 / 结构不认识时返回空列表，由调用方按原有语义如实报错。
    """

    arrays_path = path.with_suffix(".npz")

    if not arrays_path.is_file():
        return []

    try:
        import numpy as np

        with np.load(arrays_path) as data:

            if "values" not in data:
                return []

            array = np.atleast_2d(np.asarray(data["values"], dtype=float))

            return [[float(x) for x in row] for row in array]

    except Exception:                                              # noqa: BLE001
        return []


def read_operating_point(runs_dir, run_id: str | None = None,
                         tail: int = 500) -> OperatingPoint | None:
    """从真实仿真记录中取稳态工作点；没有记录时返回 None。"""

    if runs_dir is None:
        return None

    root = Path(runs_dir)

    if not root.is_dir():
        return None

    if run_id:
        path = root / (run_id + ".json")

        if not path.is_file():
            raise TheoryError("指定的仿真记录不存在：%s" % path)

    else:
        files = sorted(root.glob("run_*.json"))

        if not files:
            return None

        path = files[-1]

    with path.open(encoding="utf-8") as handle:
        run = json.load(handle)

    values = run.get("values") or []

    if len(values) <= max(CH_INDUCTOR, CH_BUS, CH_INPUT):
        values = _values_from_arrays_file(path)

    if len(values) <= max(CH_INDUCTOR, CH_BUS, CH_INPUT):
        raise TheoryError("仿真记录 %s 通道数不足（%d），无法取工作点"
                          % (path.name, len(values)))

    i_l = _tail_mean(values[CH_INDUCTOR], tail)
    v_out = _tail_mean(values[CH_BUS], tail)
    v_in = _tail_mean(values[CH_INPUT], tail)

    r_eq = None

    if v_in > 0.0 and v_out > 0.0 and abs(i_l) > 1e-6:
        r_eq = (v_out * v_out) / (v_in * abs(i_l))

    return OperatingPoint(
        v_in=v_in, v_out=v_out, i_l=i_l,
        run_id=run.get("run_id") or path.stem,
        source=("真实仿真 %s 末段 %d 采样稳态均值：VHV=%.3f V，Vl=%.3f V，"
                "iL=%.3f A" % (run.get("run_id") or path.stem, tail,
                               v_out, v_in, i_l)),
        r_equivalent=r_eq,
    )


# ---------------------------------------------------------------------------
# 母线外部电源支路（外部源 + 串联电阻 → 母线）
# ---------------------------------------------------------------------------

def _numeric(data: dict, keys):
    """按顺序取第一个能转成 float 的参数值；取不到返回 None（不做猜测）。"""

    for key in keys:
        if key in data:
            try:
                return float(data[key])

            except (TypeError, ValueError):
                return None

    return None


def _read_netlist(path):
    """读网表还原文件（.plecs 文本 → 元件参数 + 电气节点），返回 (元件, 节点, 错误)。"""

    file = Path(path)

    if not file.is_file():
        return {}, {}, "网表文件不存在：%s" % file

    components: dict = {}
    nets: dict = {}

    for line in file.read_text(encoding="utf-8", errors="replace").splitlines():
        net = NET_LINE_RE.match(line)

        if net:
            nets[net.group(1)] = [part.strip()
                                  for part in net.group(3).split(",")
                                  if part.strip()]
            continue

        part = PART_LINE_RE.match(line)

        if part:
            try:
                params = ast.literal_eval(part.group(3))

            except (ValueError, SyntaxError):
                params = {}

            if isinstance(params, dict):
                components[part.group(1).strip()] = params

    if not (components and nets):
        return {}, {}, "网表文件解析不出元件/节点：%s" % file

    return components, nets, ""


def _disk_switch_states(model_file, names):
    """从 .plecs 文本读出手动开关 s 的**保存值**（可能与内存中的值不同）。"""

    if not model_file:
        return {}, ""

    file = Path(model_file)

    if not file.is_file():
        return {}, "模型文件不存在：%s" % file

    text = file.read_text(encoding="utf-8", errors="replace")

    return {name: match.group(1)
            for name in names
            for match in [re.search(DISK_SWITCH_RE % re.escape(name), text,
                                    re.DOTALL)]
            if match}, ""


async def read_aux_branch(bridge, model_name: str, *, components: dict | None = None,
                          netlist_path=None, check_path=None,
                          model_file=None, notes: list | None = None
                          ) -> AuxSourceBranch | None:
    """读取母线外部电源支路：外部源值、串联电阻、所连母线、支路状态与证据来源。

    证据来源（全部只读，不重新仿真、不写模型）：
        - 参数：MCP get_component 实时读取外部源、串联电阻与开关 s 值；
        - 连接：网表还原文件（.plecs 文本解析结果）中的电气节点行，逐字引用；
        - 状态：V4.2 对照实验记录（Step 抬压后外部源电流是否覆盖负载）。

    任何一项读不到都只记 warning，绝不猜测填充；连外部源都读不到时返回 None，
    原因写进 `notes`（由调用方决定是否上抛为 warning）。
    """

    notes = notes if notes is not None else []
    comps = dict(AUX_DEFAULTS)

    if components:
        comps.update({key: value for key, value in components.items()
                      if key in AUX_DEFAULTS and value})

    base = model_name.rstrip("/")
    warnings: list = []
    param_lines: list = []

    # ---------- 1. 外部电源（参数） ----------
    source = comps["aux_source"]
    src_path = "%s/%s" % (base, source)

    try:
        src_data = await bridge.get_component(src_path)

    except Exception as exc:                                     # noqa: BLE001
        notes.append("未读到外部电源 %s（%s）：本次不记录外部电源支路"
                     % (src_path, exc))
        return None

    v_after = _numeric(src_data, AUX_VALUE_KEYS)

    if v_after is None:
        warnings.append("外部电源 %s 没有可解析的电压参数（实际返回：%s）"
                        % (src_path, sorted(src_data)))

    shown = [(key, src_data[key]) for key in ("Time", "Before", "After")
             if key in src_data]

    if not shown:
        shown = [(key, src_data[key]) for key in AUX_VALUE_KEYS if key in src_data]

    param_lines.append("%s（Type=%s）→ %s"
                       % (src_path, src_data.get("Type", "未知"),
                          ", ".join("%s=%s" % item for item in shown)
                          or "无整定参数"))

    # ---------- 2. 串联电阻（参数） ----------
    resistor = comps["aux_series_resistor"]
    r_path = "%s/%s" % (base, resistor)
    series_r = None

    try:
        r_data = await bridge.get_component(r_path)

    except Exception as exc:                                     # noqa: BLE001
        warnings.append("未读到串联电阻 %s（%s）" % (r_path, exc))

    else:
        series_r = _numeric(r_data, ("R",))

        if series_r is None:
            warnings.append("串联电阻 %s 没有参数 R（实际返回：%s）"
                            % (r_path, sorted(r_data)))

        else:
            param_lines.append("%s（Type=%s）→ R=%g"
                               % (r_path, r_data.get("Type", "未知"), series_r))

    # ---------- 3. 手动开关（参数） ----------
    switches: dict = {}

    for name in comps["aux_switches"]:
        try:
            switches[name] = (await bridge.get_component(
                "%s/%s" % (base, name))).get("s")

        except Exception:                                        # noqa: BLE001
            switches[name] = None

    # ---------- 4. 连接关系（网表还原文件的电气节点行） ----------
    bus_anchor = comps["aux_bus_anchor"]
    netlist_file = Path(netlist_path) if netlist_path else AUX_DEFAULT_NETLIST
    comp_table, nets, net_error = _read_netlist(netlist_file)
    bus_node = None
    bus_members: list = []
    far_node = None
    far_members: list = []
    connect_lines: list = []

    if net_error:
        warnings.append("%s：连接关系无法核实，支路状态记为 unknown" % net_error)

    else:
        for net_name, members in nets.items():
            names = {member.split(":")[0].strip() for member in members}

            if bus_node is None and resistor in names and bus_anchor in names:
                bus_node, bus_members = net_name, members

            elif far_node is None and net_name != bus_node and resistor in names:
                far_node, far_members = net_name, members

        if bus_node is None:
            warnings.append("网表 %s 里找不到同时含 %s 与母线锚点 %s 的节点"
                            % (netlist_file.name, resistor, bus_anchor))

        else:
            connect_lines.append("%s 节点 %s（%d 端子）：%s"
                                 % (netlist_file.name, bus_node,
                                    len(bus_members), ", ".join(bus_members)))

        if far_node is not None:
            connect_lines.append("%s 节点 %s（%d 端子）：%s"
                                 % (netlist_file.name, far_node,
                                    len(far_members), ", ".join(far_members)))

        # 网表 vs 实时读取的一致性检查（防止拿过期产物当证据）
        listed_r = comp_table.get(resistor, {}).get("R")

        if listed_r is not None and series_r is not None:
            try:
                if abs(float(listed_r) - series_r) > 1e-12:
                    warnings.append("网表记录 %s.R=%s 与实时读取 %g 不一致，"
                                    "连接证据可能已过期"
                                    % (resistor, listed_r, series_r))

            except (TypeError, ValueError):
                pass


    # ---------- 5. 支路状态（引用已有对照实验记录，不重新仿真） ----------
    check_file = Path(check_path) if check_path else AUX_DEFAULT_CHECK
    state = "unknown"
    state_line = ""

    if check_file.is_file():
        try:
            check = json.loads(check_file.read_text(encoding="utf-8"))

        except (ValueError, OSError) as exc:
            check = None
            warnings.append("对照实验记录 %s 无法解析：%s" % (check_file, exc))

        if check and (check.get("conclusion") or {}).get(
                "aux_branch_connected_in_baseline") is True:
            experiment = check.get("experiment") or {}
            measured = check.get("measured") or {}
            analysis = check.get("analysis") or {}
            changed = (experiment.get("changes_vs_baseline") or {}).get("Step.After")
            state = "connected"
            state_line = (
                "%s 的对照实验（run %s：Step.After %s V、母线 %s V）实测外部源电流 "
                "%s A = %s W，与负载 %s W 相差 %s%%，而变换器 iL 稳态均值仅 %s A"
                "（若该支路不在网应约 %s A）→ 支路导电在网"
                % (check_file.name, experiment.get("run_id", "-"),
                   ("→".join("%g" % v for v in changed)
                    if isinstance(changed, (list, tuple)) and changed else "?"),
                   measured.get("v_bus_tail_mean_v", "?"),
                   analysis.get("aux_current_a", "?"),
                   analysis.get("aux_power_into_bus_w", "?"),
                   analysis.get("load_power_r4_w", "?"),
                   analysis.get("aux_vs_load_diff_pct", "?"),
                   measured.get("i_l_tail_mean_a", "?"),
                   analysis.get("counterfactual_iL_if_aux_branch_absent_a", "?")))

    if state != "connected":
        warnings.append("%s 未给出「支路在网」的实测结论，支路状态记为 unknown"
                        % check_file.name)

    # ---------- 6. 开关状态的诚实说明（s 不能只凭参数解码） ----------
    disk_states, disk_error = _disk_switch_states(model_file, comps["aux_switches"])
    switch_line = "内存 s = %s" % ", ".join(
        "%s:%s" % (name, "%g" % value if isinstance(value, float) else value)
        for name, value in switches.items())

    if disk_states:
        switch_line += "；%s 保存值 s = %s" % (
            Path(model_file).name,
            ", ".join("%s:%s" % item for item in disk_states.items()))
        drift = [name for name, value in switches.items()
                 if name in disk_states and str(value) != str(disk_states[name])]

        if drift:
            warnings.append(
                "手动开关 %s 的内存 s 值与 .plecs 保存值不一致（内存 %s / 盘上 %s）："
                "s 无法只凭参数解码，支路是否在网以实测证据为准"
                % ("/".join(drift),
                   {name: switches[name] for name in drift},
                   {name: disk_states[name] for name in drift}))

    elif disk_error:
        switch_line += "；%s" % disk_error

    return AuxSourceBranch(
        source=source,
        source_type=str(src_data.get("Type") or ""),
        v_before=_numeric(src_data, ("Before",)),
        v_after=v_after,
        t_step=_numeric(src_data, ("Time",)),
        series_resistor=resistor,
        series_resistance=series_r,
        bus_node=bus_node,
        bus_members=bus_members,
        bus_anchor=bus_anchor,
        far_node=far_node,
        switches=switches,
        switch_states_on_disk=disk_states,
        state=state,
        evidence={
            "参数": "；".join(param_lines),
            "连接": "；".join(connect_lines),
            "开关": switch_line,
            "状态": state_line,
        },
        warnings=warnings,
    )


# ---------------------------------------------------------------------------
# 电路参数（来自 MCP get_component，只读）
# ---------------------------------------------------------------------------

async def read_circuit(bridge, model_name: str, *, components: dict | None = None,
                       vin_override: float | None = None,
                       runs_dir=None, run_id: str | None = None,
                       tail: int = 500, aux_branch: bool = True,
                       aux_netlist_path=None, aux_check_path=None,
                       model_file=None) -> Circuit:
    """通过 MCP get_component 从当前 PLECS 模型读取真实电路参数。"""

    comps = dict(DEFAULT_COMPONENTS)

    if components:
        for key, value in components.items():
            if not value or key in AUX_DEFAULTS:
                continue        # 外部电源支路的角色不走 RLC 严格读取

            if key not in DEFAULT_COMPONENTS:
                raise TheoryError("未知的元件角色 %r（RLC 可用：%s；外部支路可用：%s）"
                                  % (key, sorted(DEFAULT_COMPONENTS),
                                     sorted(AUX_DEFAULTS)))

            comps[key] = value

    values: dict = {}
    sources: dict = {}
    extras: dict = {}
    warnings: list = []

    for role, name in comps.items():
        path = "%s/%s" % (model_name, name)

        try:
            data = await bridge.get_component(path)

        except Exception as exc:                                # noqa: BLE001
            raise TheoryError("读取元件 %s 失败：%s" % (path, exc))

        key = None
        raw = None

        for candidate in PARAM_KEYS.get(role, ()):
            if candidate in data:
                key = candidate
                raw = data[candidate]
                break

        if key is None:
            raise TheoryError("元件 %s 未读到参数 %s（实际返回：%s）"
                              % (path, "/".join(PARAM_KEYS.get(role, ())),
                                 sorted(data)))

        try:
            number = float(raw)

        except (TypeError, ValueError):
            raise TheoryError("元件 %s 的参数 %s=%r 不是可解析的数值"
                              % (path, key, raw))

        if number <= 0.0:
            raise TheoryError("元件 %s 的参数 %s=%g 不为正，无法参与理论计算"
                              % (path, key, number))

        values[role] = number
        sources[role] = "%s → %s=%g" % (path, key, number)

    for role in ("cap_input", "load_alt"):
        if role in values:
            extras[role] = values[role]

    op = read_operating_point(runs_dir, run_id, tail)

    if vin_override is not None:
        v_in = float(vin_override)
        v_in_source = "显式指定 Vin=%.6g V" % v_in

    elif op is not None:
        v_in = op.v_in
        v_in_source = ("真实仿真 %s 的低压侧(ch%d)稳态均值 %.3f V"
                       % (op.run_id, CH_INPUT, op.v_in))

    else:
        raise TheoryError("缺少电流环输入侧电压 Vin：results/runs 里没有真实仿真"
                          "记录，请显式指定 Vin")

    if v_in <= 0.0:
        raise TheoryError("输入侧电压 Vin=%.6g V 不为正，无法参与理论计算" % v_in)

    r_load = values["load"]
    load_source = sources["load"]

    if op is not None and op.r_equivalent:
        dev = abs(op.r_equivalent - r_load) / max(r_load, 1e-12)

        if dev <= 0.2:
            load_source += ("（与实测功率估算 R=Vout²/(Vin·|iL|)=%.2f Ω 吻合，"
                            "偏差 %.1f%%）" % (op.r_equivalent, dev * 100.0))

        else:
            warnings.append(
                "负载元件 %s=%.4g Ω 与实测功率估算 %.2f Ω 偏差 %.0f%%，"
                "本轮改用实测等效电阻参与计算"
                % (comps["load"], r_load, op.r_equivalent, dev * 100.0))
            r_load = op.r_equivalent
            load_source = "实测等效电阻 R=Vout²/(Vin·|iL|)=%.3f Ω" % r_load

    # 母线外部电源支路（不是 RLC 参数，单独读取并记录证据）
    aux = None

    if aux_branch:
        aux = await read_aux_branch(bridge, model_name, components=components,
                                    netlist_path=aux_netlist_path,
                                    check_path=aux_check_path,
                                    model_file=model_file, notes=warnings)

        if aux is not None:
            warnings.extend(aux.warnings)

            if aux.state == "connected":
                warnings.append(
                    "母线上常接外部电源支路（%s ≈ %s V，串 %s = %s Ω）：母线节点不是纯 C∥R，"
                    "电压环对象与超调判读需把该支路计入"
                    % (aux.source,
                       "未读到" if aux.v_dc is None else "%g" % aux.v_dc,
                       aux.series_resistor,
                       "未读到" if aux.series_resistance is None
                       else "%g" % aux.series_resistance))

    return Circuit(
        L=values["inductor"],
        r=values["inductor_esr"],
        C=values["cap_bus"],
        R=r_load,
        f_sw=values["carrier"],
        v_in=v_in,
        v_out=(op.v_out if op is not None else None),
        op=op,
        extras=extras,
        sources={
            "L": sources["inductor"],
            "r": sources["inductor_esr"],
            "C": sources["cap_bus"],
            "R": load_source,
            "f_sw": sources["carrier"],
            "v_in": v_in_source,
        },
        warnings=warnings,
        aux_branch=aux,
    )


def render_circuit(circuit: Circuit) -> list:
    """电路参数与来源（逐行，便于写日志/摘要）。"""

    lines = [
        "电感 L = %.6g H    来源：%s" % (circuit.L, circuit.sources.get("L")),
        "电感等效串联电阻 r = %.6g Ω    来源：%s"
        % (circuit.r, circuit.sources.get("r")),
        "母线电容 C = %.6g F    来源：%s" % (circuit.C, circuit.sources.get("C")),
        "负载等效电阻 R = %.6g Ω    来源：%s"
        % (circuit.R, circuit.sources.get("R")),
        "开关频率 fsw = %.6g Hz    来源：%s"
        % (circuit.f_sw, circuit.sources.get("f_sw")),
        "输入侧电压 Vin = %.6g V    来源：%s"
        % (circuit.v_in, circuit.sources.get("v_in")),
    ]

    topo = circuit.topology()
    lines.append("工作模式判定：%s（依据：%s）" % (topo["mode"], topo["basis"]))

    if circuit.extras:
        lines.append("其它只读记录：%s"
                     % "，".join("%s=%g" % (k, v)
                                for k, v in sorted(circuit.extras.items())))

    if circuit.aux_branch is not None:
        lines.extend(circuit.aux_branch.render())

    return lines
