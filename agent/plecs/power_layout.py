"""功率级原理图布局与朝向规范（V8.5）。

这份文件是「单相全桥逆变功率回路」反复返工后固化下来的经验，目的只有一个：
**先生成一张朝向正确、线不穿器件的图，再谈连通性**。以后自动搭建/手动调用
都先过这里的规则，不要再靠反复截图调参。

一、为什么朝向必须先用规范钉死
-----------------------------
PLECS 的 `Direction` / `Flipped` 会改变符号的画法，也会改变端口在画面上的
左右/上下位置。实测踩过的坑：

  * `Inductor` / `Resistor` 横向串接用 `right` 时端口是**镜像**的：
    1 号端子在右、2 号端子在左。于是 L1.2 在左、RL1.1 在右，连线直接穿过
    两个符号——这正是「线从器件中间穿过去」的根因。横向串接必须用 `left`
    （1 在左、2 在右），官方 BUCK / H 桥 demo 就是这个写法。
  * `DCVoltageSource` 用 `Direction down + Flipped off` 时 + 会镜像到下方；
    母线正极在上时必须用 `Direction down + Flipped on`（BUCK 官方样例字段）。
  * `Capacitor` 同理：`down + flipped on` 时 + 在上。
  * `Voltmeter` 用 `up + flipped off`：1 在上、2 在下、3（信号）在右；
    若用 `down`，信号端口跑到左侧，接右侧 Out 时就会穿过圆圈。
  * `Ground` 用 `up`，地符号才是竖线朝上、横线朝下。
  * `MosfetWithDiode` 用 `up + off`：1（漏极）在上、2（源极）在下。

二、功率级梯状布局（已验证的单相全桥写法）
-----------------------------------------
  * 上下两条母线轨道：`bus_plus_y`（上）、`bus_minus_y`（下）；
  * 双桥臂竖直：左腿 / 右腿各两只 MOSFET，中点分别错开到
    `left_mid_y` / `right_mid_y`，避免两条输出轨在桥臂处短接；
  * 左中点 → L1 → RL1 → LINE 轨；右中点先下到 `right_mid_y`，经
    `neutral_channel_x` 的专用竖直通道下到 L2 → RL2 → NEUTRAL 轨；
  * 电容组竖挂在 LINE / NEUTRAL 两条轨之间，负载在最右，电压表跨负载；
  * 间距沿用实测安全值：水平 ≥ 120、竖直 ≥ 80（元件框很小，30 的避障边距
    已足够，80 会把每个元件扩成 200 宽的禁区、逼出大 U 形飞线）。

三、布线顺序（不要边摆边连）
---------------------------
  1. 先按本模块的 `apply_orientation` 把方向/镜像定死；
  2. 再按梯状布局放坐标；
  3. 最后布线：端子级、正交、不穿元件本体；
  4. 用 `validate_layout` 自检：朝向 / 折点落框 / 斜线 / 穿本体。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .component_placer import PlecsDocument
from .routing import terminal_xy
from .symbol_size import box_rect


# ---------------------------------------------------------------------------
# 1. 朝向规范
# ---------------------------------------------------------------------------

# (Type, Role) -> (rotation, flipped, 说明)
ORIENTATION_PRESETS = {
    ("DCVoltageSource", "bus"): (
        90, "on", "母线正在上：down+on 时 1(+) 在顶部，2(-) 在底部"),
    ("Capacitor", "shunt"): (
        90, "on", "down+on：1(+) 在上、2(-) 在下"),
    ("Inductor", "series"): (
        180, "off", "横向串接用 left：1 在左、2 在右（right 会镜像）"),
    ("Resistor", "series"): (
        180, "off", "横向串接用 left：1 在左、2 在右"),
    ("Resistor", "shunt"): (
        90, "on", "竖直挂载：1 在上、2 在下"),
    ("Resistor", "load"): (
        90, "on", "竖直负载：1 在上、2 在下"),
    ("Voltmeter", "measure"): (
        270, "off", "up+off：1 上、2 下、3 信号在右"),
    ("Ground", "reference"): (
        270, "off", "up：接地横线朝下"),
    ("MosfetWithDiode", "leg"): (
        270, "off", "up+off：1 漏极在上、2 源极在下、3 栅极在左"),
    ("Diode", "freewheel"): (
        270, "on", "续流二极管：阴极朝开关节点（BUCK 官方样例）"),
}

# 未给 Role 时的类型默认值（只放“没有歧义”的类型）
TYPE_DEFAULTS = {
    "DCVoltageSource": (90, "on", "默认母线源：+ 朝上"),
    "Capacitor": (90, "on", "默认竖直：+ 朝上"),
    "Voltmeter": (270, "off", "默认 up：信号端口朝右"),
    "Ground": (270, "off", "默认 up：接地横线朝下"),
    "MosfetWithDiode": (270, "off", "默认 up：漏极在上"),
}


def orientation_for(component_type: str, role: str | None = None):
    """返回 `(rotation, flipped, 说明)`；查不到返回 None。"""

    if role:
        preset = ORIENTATION_PRESETS.get((component_type, role))

        if preset:
            return preset

    return TYPE_DEFAULTS.get(component_type)


def apply_orientation(parts, roles: dict | None = None) -> list:
    """给未显式给 `rotation` / `flipped` 的元件补上规范朝向。

    `parts` 是 build 接口的原始 dict 列表（会被就地修改并返回）。
    `roles` 可选：`{元件名: role}`；也可直接在 part dict 里写 `"role": ...`。
    显式给出的 rotation/flipped 不会被覆盖——规范只补空缺，尊重调用方。
    """

    for part in parts:
        if not isinstance(part, dict):
            continue

        kind = part.get("type") or part.get("component_type")

        if not kind:
            continue

        name = part.get("name")
        role = part.get("role") or (roles or {}).get(name)
        preset = orientation_for(str(kind), role)

        if preset is None:
            continue

        rotation, flipped, _note = preset

        if part.get("rotation") is None:
            part["rotation"] = rotation

        if part.get("flipped") is None:
            part["flipped"] = flipped

        # role 只是给本模块用的提示，不传给 PLECS 的 PartSpec
        part.pop("role", None)

    return parts


# ---------------------------------------------------------------------------
# 2. 已验证的梯状布局参数（单相全桥功率级）
# ---------------------------------------------------------------------------

POWER_LADDER = {
    "bus_plus_y": 20,
    "bus_minus_y": 360,
    "left_leg_x": 300,
    "right_leg_x": 430,
    "leg_top_y": 60,
    "leg_bottom_y": 300,
    "left_mid_y": 130,
    "right_mid_y": 160,
    "neutral_channel_x": 520,
    "line_rail_y": 130,
    "neutral_rail_y": 310,
    "ground_y": 430,
    "filter_start_x": 560,
    "cap_row_x": (820, 880, 940),
    "load_x": 1040,
    "meter_x": 1160,
    "output_x": 1240,
}

# 控制链布局规范（V8.6）：这是控制链反复返工后固化的规则
CONTROL_LAYOUT = {
    "voltage_row_y": 540,      # SINE -> SumV -> PIDv -> SumFF -> iref
    "current_row_y": 760,      # SumI -> PIDi -> Kneg
    "pwm_row_y": 980,          # TRI -> SumCp/SumCn -> 比较器
    "sum_orientation": 270,    # direction up：输入在左、输出在右
    "pid_orientation": 270,    # direction up：宽框，输入左、输出右
    "label_policy": (
        "共享/分叉信号在源头放 Goto、每个目标端口放 From；"
        "Goto/From 不并排串联，连线只保留端口到标签的短接线"),
    "comparator_output": "输出标签放在比较器正右方同一高度，避免先右后上的多余折点",
}


def describe_control_rules() -> str:
    """控制链布线规范摘要（写进文档/自检报告）。"""

    return "\n".join([
        "控制链布局规范（V8.6）",
        "  1. 三行从左到右：电压环 / 电流环 / PWM，不上下乱跳。",
        "  2. Sum/PID 用 direction up（rotation 270）：输入左、输出右。",
        "  3. 共享信号用 Goto/From 标签：源头 Goto、目标端 From；不并排串联。",
        "  4. 不给共享信号拉长分支；连线只保留端口到标签的短接线。",
        "  5. 比较器输出标签同高度放右侧，避免多余竖折。",
    ])


def describe_rules() -> str:
    """人类可读的规范摘要（写进构建报告/文档）。"""

    return "\n".join([
        "功率级布局规范（V8.5）",
        "  1. 先定朝向，再摆坐标，最后布线；不要边摆边连。",
        "  2. 横向 L/R 串接用 left（1 左 2 右）；用 right 会把端口镜像，线会穿器件。",
        "  3. 母线源用 down+flipped on（+ 在上）；电容同理。",
        "  4. 电压表用 up（1 上 2 下 3 右）；GND 用 up；MOSFET 用 up。",
        "  5. 母线上下轨 + 双桥臂 + 中点错层 + 右侧 LC/负载的梯状布局。",
        "  6. 布线端子级、正交、不穿元件本体；构建后必须过 validate_layout。",
        "",
        describe_control_rules(),
    ])


# ---------------------------------------------------------------------------
# 3. 布局自检
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class LayoutFinding:
    level: str          # "error" / "warning"
    message: str

    def describe(self) -> str:
        return "[%s] %s" % (self.level, self.message)


def _inside(point, rect, margin: float = 2.0) -> bool:
    x1, y1, x2, y2 = rect

    return (x1 - margin <= point[0] <= x2 + margin
            and y1 - margin <= point[1] <= y2 + margin)


def _hits(rect, a, b) -> bool:
    x1, y1, x2, y2 = rect
    ax, ay = a
    bx, by = b

    if ay == by:
        if not (y1 <= ay <= y2):
            return False

        lo, hi = sorted((ax, bx))
        return lo <= x2 and hi >= x1

    if ax == bx:
        if not (x1 <= ax <= x2):
            return False

        lo, hi = sorted((ay, by))
        return lo <= y2 and hi >= y1

    return True


def _near(point, terminals, radius: float = 14.0) -> bool:
    return any(abs(point[0] - t[0]) <= radius
               and abs(point[1] - t[1]) <= radius
               for t in terminals)


def validate_layout(model_path) -> list:
    """按本模块规范检查一张 .plecs，返回 `[LayoutFinding]`。"""

    document = PlecsDocument.load(model_path)
    findings: list = []
    blocks = {b.name: b for b in document.components}
    positions = {b.name: tuple(b.position) for b in document.components}
    directions = {b.name: (b.direction or "right") for b in document.components}
    kinds = {b.name: b.component_type for b in document.components}
    rects = {
        b.name: box_rect(b.position, b.component_type, b.direction)
        for b in document.components
    }

    # 3.1 朝向规范
    for b in document.components:
        kind = b.component_type
        direction = (b.direction or "right").lower()
        flipped = (b.flipped or "off").lower()

        if kind == "DCVoltageSource" and direction == "down" and flipped == "off":
            findings.append(LayoutFinding(
                "error",
                "%s(Vdc) 用 down+flipped off：+ 会被镜像到下方，"
                "母线正极在上时会反接；应改 flipped=on" % b.name))

        if kind == "Ground" and direction not in ("up", "down"):
            findings.append(LayoutFinding(
                "warning",
                "%s(Ground) 方向为 %s：地符号横放；建议 up" % (b.name, direction)))

        if kind == "Voltmeter" and direction == "down":
            findings.append(LayoutFinding(
                "warning",
                "%s(Voltmeter) 用 down：信号端口在左，接右侧 Out 会穿圆圈；"
                "建议 up" % b.name))

        if kind == "Capacitor" and direction == "down" and flipped == "off":
            findings.append(LayoutFinding(
                "warning",
                "%s(Capacitor) 用 down+flipped off：+ 可能朝下；建议 flipped=on"
                % b.name))

        if kind in ("Inductor", "Resistor") and direction == "right":
            findings.append(LayoutFinding(
                "warning",
                "%s(%s) 用 right：端口左右镜像，横向串接容易穿符号；"
                "串接建议 left" % (b.name, kind)))

    # 3.1b 控制链信号布线：禁止长信号分支、禁止 Goto/From 并排串联
    tags: dict = {}

    for b in document.components:
        if b.component_type in ("Goto", "From"):
            tag = dict(b.parameters).get("Tag")
            tags.setdefault(tag, []).append(b)

    for tag, items in tags.items():
        gotos = [b for b in items if b.component_type == "Goto"]
        froms = [b for b in items if b.component_type == "From"]

        for g in gotos:
            for f in froms:
                if (abs(g.position[0] - f.position[0]) < 60
                        and abs(g.position[1] - f.position[1]) < 60):
                    findings.append(LayoutFinding(
                        "warning",
                        "%s/%s（tag=%s）并排过近：Goto/From 只应放在源头和"
                        "目标端口，不能串在同一条线上" % (g.name, f.name, tag)))

    for connection in document.connections:
        if connection.get("type") != "Signal":
            continue

        if any(link.get("points") for link in connection.get("links") or []):
            findings.append(LayoutFinding(
                "warning",
                "信号 %s.%s 带长折点/分支：共享信号请用端口就近的 "
                "Goto/From，不要拉长分支"
                % (connection.get("src"), connection.get("src_terminal"))))

    # 3.2 折点不得落在任何元件框内（只查电气线；信号线允许 Simulink 风格斜直连）
    for connection in document.connections:
        if connection.get("type") == "Signal":
            continue

        for link in connection.get("links") or []:
            for point in link.get("points") or []:
                for name, rect in rects.items():
                    if _inside(point, rect):
                        findings.append(LayoutFinding(
                            "error",
                            "%s.%s → %s.%s 的折点 %r 落在 %s(%s) 的符号框内"
                            % (connection.get("src"),
                               connection.get("src_terminal"),
                               link.get("to"), link.get("to_terminal"),
                               tuple(point), name, kinds.get(name))))

    # 3.3 斜线 / 穿本体（只查电气线）
    for connection in document.connections:
        if connection.get("type") == "Signal":
            continue

        src = connection.get("src")
        src_terminal = connection.get("src_terminal")
        start = terminal_xy(src, src_terminal, positions, directions, kinds)

        if start is None:
            continue

        for link in connection.get("links") or []:
            dst = link.get("to")
            dst_terminal = link.get("to_terminal")
            end = terminal_xy(dst, dst_terminal, positions, directions, kinds)

            if end is None:
                continue

            points = ([start] + [tuple(p) for p in link.get("points") or []]
                      + [end])
            terminals = [start, end]

            for a, b in zip(points, points[1:]):
                if a[0] != b[0] and a[1] != b[1]:
                    findings.append(LayoutFinding(
                        "error",
                        "%s.%s → %s.%s 有斜线段 %r → %r"
                        % (src, src_terminal, dst, dst_terminal, a, b)))
                    continue

                for name, rect in rects.items():
                    if name in (src, dst):
                        continue

                    if _hits(rect, a, b) and not (
                            _near(a, terminals) or _near(b, terminals)):
                        findings.append(LayoutFinding(
                            "warning",
                            "%s.%s → %s.%s 的线段 %r → %r 穿过 %s(%s)"
                            % (src, src_terminal, dst, dst_terminal,
                               a, b, name, kinds.get(name))))

    return findings


def format_findings(findings) -> str:
    if not findings:
        return "布局规范检查：全部通过（朝向 / 折点 / 正交 / 穿本体）。"

    errors = sum(1 for item in findings if item.level == "error")
    warnings = len(findings) - errors

    return "\n".join(
        ["布局规范检查：error %d，warning %d" % (errors, warnings)]
        + ["  " + item.describe() for item in findings])

