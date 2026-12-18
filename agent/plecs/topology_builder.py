"""PLECS 拓扑自动生成（V5.2：第一个拓扑 = 开环 BUCK 降压变换器）。

职责边界
--------
- **只做拓扑层**：元件清单 + 参数 + 坐标 + 连接表。底层能力全部复用
  `component_placer`（元件块构造 / 字段打补丁 / 另存为 / 根 Name 改写）与
  `component_wirer`（真实 `Connection` 写入与回读校验），本模块不重写它们。
- **元件模板一律来自真实 `.plecs` 文件**：字段顺序、参数名与默认值、端子编号
  都从模板元件及同类型元件的已有连线里抄。查不到类型 / 端子 / 参数名就抛
  `TopologyError`，**绝不猜测**——宁可拒绝生成，也不产出“看着成功、其实接错”
  的电路。
- **端子语义的证据链**（本模块 `_BUCK_LINKS` 的端子号按下列实测证据填写）：
    * `DCVoltageSource` 1=正极 2=负极
      （证据：boost_converter_multiplier.plecs 里 V_dc:1→电感→开关，V_dc:2 与
      开关源极、负载下端同网）
    * `Mosfet` 1=漏极 2=源极 3=栅极
      （证据：同文件中 PulseGenerator:1 --Signal--> T1:3；BUCK.plecs 中
      FETD2:1→V_dc1:1、FETD2:2→L2:1、From3:1 --Signal--> FETD2:3）
    * `Diode` 1=阳极 2=阴极（证据：同文件 D4:1 接开关节点、D4:2 接输出正端）
    * `Capacitor` 1=正端（证据：C4:1 接输出正端、C4:2 接回流母线）
    * `Inductor` / `Resistor` 1/2 对称（只影响电流/电压显示方向）
    * `PulseGenerator` 1=信号输出；`Voltmeter` 1/2=电气端、3=信号输出；
      `Ground` 1=接地端；`Output` 1=信号输入（证据：双向DCDC.plecs Am1:3→Out1:1）
- **只写新文件**：元件先写进临时目录的副本，再由连线模块写到目标路径；
  绝不写回输入模型，不调用 plecs.set / plecs.save / plecs.simulate。
- **写入后自证**：重新解析生成的文件，核对元件/参数/坐标/电气网络/信号线、
  输入模型原有内容与仿真设置是否原样保留；任一项不符即报错并删除半成品。
"""

from __future__ import annotations

import hashlib
import math
import re
import tempfile
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .component_placer import (ComponentBlock, PlacementError, PlecsDocument,
                               _block_end, _component_fields,
                               _ensure_direct_field, _format_field,
                               _patch_parameter_value, _quote, unique_name)
from .component_wirer import (ELECTRICAL_WIRE_TYPE, SIGNAL_WIRE_TYPE,
                              connect_components_batch, electrical_nets,
                              list_connections)
from . import template_cache
from .install_paths import install_subdirs
from .routing import (BOX_HALF_HORIZONTAL, BOX_HALF_VERTICAL, GRID,
                      outside_symbols, relative_points, route_from,
                      route_points)

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

# GRID 由 routing 提供（布线算法的网格必须与放置网格同源，见 routing.py）

SCHEMATIC_BLOCK = "Schematic"

DEFAULT_PREFIX = "BUCK"
DEFAULT_SHOW = "on"

# 模板模型的搜索目录（真实 PLECS 安装里的模型库；只读扫描）
# 模板模型的搜索目录（真实 PLECS 安装里的模型库；只读扫描）
# 4.7.5 与 4.8.2 可并存：两套安装的 examples/demos 都扫一遍；
# 用户工程目录与 MODE 库仍在 4.7.5 安装目录下（4.8.2 没有这两个目录）。
TEMPLATE_ROOTS = (
    Path(r"D:\PLECS4.7.5\projects"),
    Path(r"D:\PLECS4.7.5\examples"),
    Path(r"D:\PLECS4.7.5\MODE"),
    Path(r"D:\PLECS4.7.5\tsps"),
    Path(r"D:\PLECS4.8.2\examples"),
    Path(r"D:\PLECS4.8.2\demos"),
    Path(r"D:\PLECS4.8.2\tsps"),
)

# 队友机器上的 PLECS 不在 D:\PLECS4.x 时设 PLECS_INSTALL_DIR（见 install_paths.py），
# 它的这些子目录会排在最前面；未设置时为空元组，TEMPLATE_ROOTS 与原来逐字一致。
_ENV_TEMPLATE_ROOTS = install_subdirs(
    "projects", "examples", "MODE", "tsps", "demos")

if _ENV_TEMPLATE_ROOTS:
    TEMPLATE_ROOTS = _ENV_TEMPLATE_ROOTS + TEMPLATE_ROOTS

# 默认布局大小（供 origin 缺省时估算放置区域）
LAYOUT_WIDTH = 1120
LAYOUT_HEIGHT = 500
MARGIN = 100

# 进程内候选模板记忆（见 _candidates_cached）
_CANDIDATE_MEMO: dict = {}


class TopologyError(PlacementError):
    """拓扑生成失败：输入参数非法、模板/端子/参数名无证据、写入后自证不符。"""


# ---------------------------------------------------------------------------
# 数值与文本工具（不猜测格式：数值统一按 %.12g 写入 PLECS 表达式）
# ---------------------------------------------------------------------------

def _finite_number(value, label: str) -> float:
    """把输入转成有限浮点数（拒绝 bool / 非数字 / nan / inf）。"""

    if isinstance(value, bool):
        raise TopologyError("%s 必须是数值，收到布尔值 %r" % (label, value))

    try:
        number = float(value)

    except (TypeError, ValueError):
        raise TopologyError("%s 必须是数值，收到 %r" % (label, value))

    if not math.isfinite(number):
        raise TopologyError("%s 必须是有限数值，收到 %r" % (label, value))

    return number


def _positive(value, label: str) -> float:
    number = _finite_number(value, label)

    if number <= 0:
        raise TopologyError("%s 必须大于 0，收到 %r" % (label, value))

    return number


def _num(value) -> str:
    """数值 → PLECS 表达式文本（如 220e-6 → '0.00022'、20000 → '20000'）。"""

    return "%.12g" % float(value)


def _snap(value: int, label: str) -> int:
    """坐标对齐到模型网格（非网格坐标会让 PLECS 显示错位）。"""

    number = _finite_number(value, label)

    if abs(number) > 100000:
        raise TopologyError("%s 超出合理坐标范围：%r" % (label, value))

    return int(round(number / GRID) * GRID)



# ---------------------------------------------------------------------------
# 元件模板：从真实 .plecs 里抄结构（字段顺序 / 参数 / 端子证据）
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ComponentTemplate:
    """某元件类型的一份真实样板（原文 + 参数表 + 端子证据）。"""

    component_type: str
    source: Path                      # 样板所在模型文件
    sample: str                       # 样板元件名
    parameters: tuple                 # ((Variable, 默认值), ...) 顺序同文件
    terminals: tuple                  # 可用端子号（证据见 terminal_source）
    terminal_source: str
    raw_lines: tuple                  # 样板块原文（渲染时逐行打补丁）

    def parameter_names(self) -> list:
        return [name for name, _ in self.parameters]

    def default_parameters(self) -> dict:
        return {name: value for name, value in self.parameters}

    def describe(self) -> str:
        params = ", ".join("%s=%s" % pair for pair in self.parameters) or "无参数"

        return ("%s ← %s / %s：参数 %s；端子 %s（%s）"
                % (self.component_type, self.source.name, self.sample, params,
                   ", ".join(str(port) for port in self.terminals) or "未知",
                   self.terminal_source))


@dataclass
class TemplateLibrary:
    """本次生成可用的元件模板集合（缺哪个就在 require 里报错）。"""

    templates: dict = field(default_factory=dict)
    scanned: list = field(default_factory=list)

    def require(self, component_type: str) -> ComponentTemplate:
        template = self.templates.get(component_type)

        if template is None:
            raise TopologyError(
                "元件类型 %s 没有可用模板：已扫描 %d 个真实模型（%s）都没找到"
                "带端子证据的该类型元件；请用 template_models / template_roots "
                "指定含该元件的模型"
                % (component_type, len(self.scanned),
                   "、".join(path.name for path in self.scanned) or "无"))

        return template

    def require_terminals(self, component_type: str,
                          ports) -> ComponentTemplate:
        """确认该类型确实有这些端子号（证据来自真实模型的连线）。"""

        template = self.require(component_type)
        unknown = [port for port in ports if port not in template.terminals]

        if unknown:
            raise TopologyError(
                "%s 的端子 %s 无法从真实模型确认（模板 %s 只有端子 %s，证据：%s）；"
                "拒绝按猜测的端子号生成电路"
                % (component_type, list(unknown), template.source.name,
                   list(template.terminals), template.terminal_source))

        return template

    def require_parameters(self, component_type: str, names) -> ComponentTemplate:
        """确认参数名在该类型里真实存在（避免拼错的参数被当成成功写入）。"""

        template = self.require(component_type)
        known = template.parameter_names()
        unknown = [name for name in names if name not in known]

        if unknown:
            raise TopologyError(
                "%s 没有参数 %s（真实模板 %s 里的参数是 %s）"
                % (component_type, unknown, template.source.name, known or "无"))

        return template

    def describe(self) -> str:
        lines = ["元件模板库（扫描 %d 个模型）：" % len(self.scanned)]

        for component_type in sorted(self.templates):
            lines.append("  " + self.templates[component_type].describe())

        return "\n".join(lines)



def _candidate_models(model_path, models, roots) -> list:
    """候选模板模型：输入模型 → 调用方指定 → 默认模型库目录（按路径排序）。"""

    ordered: list = []
    seen: set = set()

    def push(path) -> None:
        if path is None:
            return

        candidate = Path(path)

        if candidate.suffix.lower() != ".plecs" or not candidate.is_file():
            return

        key = candidate.resolve()

        if key in seen:
            return

        seen.add(key)
        ordered.append(candidate)

    push(model_path)

    for item in (models or ()):
        push(item)

    for root in (roots if roots is not None else TEMPLATE_ROOTS):
        directory = Path(root)

        if not directory.is_dir():
            continue

        for candidate in sorted(directory.rglob("*.plecs")):
            push(candidate)

    return ordered


def _candidates_cached(model_path, models, roots):
    """候选模板列表 + 指纹的进程内记忆（V8.2 提速）。

    MCP Server 是长驻进程，而模板库（PLECS 安装目录）几乎不变；目录 rglob 与
    逐文件 stat 每次生成都会重复。这里按 (model_path, models, roots) 记住结果，
    命中后直接复用，省掉「列目录 + 指纹」这一层。

    文件级变化仍由跨进程的 template_cache.json 兜底（它比的是 mtime 指纹）；
    本缓存最坏情况是漏看本进程存活期间新增的模板文件——重启 MCP 即失效。
    设 PLECS_TEMPLATE_CACHE=off 一并关闭。
    """

    if not template_cache.cache_enabled():
        candidates = _candidate_models(model_path, models, roots)
        return candidates, template_cache.file_fingerprint(candidates)

    key = (
        str(Path(model_path).resolve()) if model_path else None,
        tuple(str(Path(item).resolve()) for item in (models or ())),
        tuple(str(Path(item))
              for item in (roots if roots is not None else TEMPLATE_ROOTS)),
    )
    hit = _CANDIDATE_MEMO.get(key)

    if hit is not None:
        return hit

    candidates = _candidate_models(model_path, models, roots)
    fingerprint = template_cache.file_fingerprint(candidates)
    _CANDIDATE_MEMO[key] = (candidates, fingerprint)

    return candidates, fingerprint


def _cache_key(needed: dict, candidates) -> str:
    """缓存键：需求（类型 + 端子号）+ 候选文件路径集合。

    mtime/大小不进 key，进的是 fingerprint —— 这样「文件内容变了」命中同一条
    条目（指纹不符 → 失效重算），「文件增删」则换新键，老条目由 LRU 淘汰。
    """

    parts = ["%s:%s" % (component_type,
                        ",".join(str(port) for port in sorted(ports)))
             for component_type, ports in sorted(needed.items())]

    names = hashlib.sha1()
    names.update("|".join(sorted(str(Path(path)) for path in candidates))
                 .encode("utf-8"))

    parts.append("files:" + names.hexdigest())

    return "|".join(parts)


def _library_to_payload(library: TemplateLibrary) -> dict:
    """把 TemplateLibrary 摊成 JSON 可存的字典（raw_lines 原样保留）。"""

    return {
        "scanned": [str(path) for path in library.scanned],
        "templates": {
            component_type: {
                "component_type": template.component_type,
                "source": str(template.source),
                "sample": template.sample,
                "parameters": [[name, value]
                               for name, value in template.parameters],
                "terminals": list(template.terminals),
                "terminal_source": template.terminal_source,
                "raw_lines": list(template.raw_lines),
            }
            for component_type, template in library.templates.items()
        },
        "timestamp": int(time.time()),
    }


def _library_from_payload(payload: dict, needed: dict):
    """从缓存条目重建 TemplateLibrary；覆盖不了需求时返回 None（退回扫描）。"""

    templates = {}

    for component_type, item in (payload.get("templates") or {}).items():

        if not isinstance(item, dict):
            return None

        try:
            templates[component_type] = ComponentTemplate(
                component_type=str(item["component_type"]),
                source=Path(item["source"]),
                sample=str(item["sample"]),
                parameters=tuple((str(name), str(value))
                                 for name, value in item["parameters"]),
                terminals=tuple(int(port) for port in item["terminals"]),
                terminal_source=str(item.get("terminal_source") or "缓存"),
                raw_lines=tuple(str(line) for line in item["raw_lines"]),
            )

        except (KeyError, TypeError, ValueError):
            return None

    for component_type, ports in needed.items():
        template = templates.get(component_type)

        if template is None:
            return None

        if not set(ports).issubset(set(template.terminals)):
            return None

    return TemplateLibrary(
        templates=templates,
        scanned=[Path(name) for name in (payload.get("scanned") or [])],
    )


def mine_templates(requirements, *, model_path=None, models=None,
                   roots=None, use_cache=None) -> TemplateLibrary:
    """扫描真实模型，为每个「类型 → 需要的端子号」找一份带证据的样板。

    requirements 形如 {"Mosfet": {1, 2, 3}, "Diode": {1, 2}}；
    找不到类型、或该类型没有对应的端子证据，直接抛 TopologyError。

    use_cache（V8.0）：None 时看环境变量 PLECS_TEMPLATE_CACHE（默认开）。
    缓存只省「重复解析同样的文件」；命中后仍按原逻辑核对端子证据，
    覆盖不了当前需求就退回完整扫描。
    """

    from .component_wirer import component_terminals

    needed = {str(key): set(int(port) for port in ports)
              for key, ports in (requirements or {}).items()}

    if not needed:
        raise TopologyError("mine_templates 需要至少一个「元件类型 → 端子号」需求")

    candidates, fingerprint = _candidates_cached(model_path, models, roots)

    # ---- 缓存查询：命中就直接返回（仍做端子覆盖性校验）----
    cache_data = None
    cache_key = None

    if use_cache is None:
        use_cache = template_cache.cache_enabled()

    if use_cache and candidates:

        try:
            cache_key = _cache_key(needed, candidates)
            cache_data = template_cache.load()
            payload = template_cache.get_entry(cache_data, cache_key,
                                               fingerprint)

            if payload is not None:
                cached = _library_from_payload(payload, needed)

                if cached is not None:
                    return cached

        except Exception:                                      # noqa: BLE001
            # 缓存出任何问题都只当作「没有缓存」，绝不影响生成
            cache_data = None

    library = TemplateLibrary()
    missing = dict(needed)

    for path in candidates:
        if not missing:
            break

        try:
            document = PlecsDocument.load(path)

        except (PlacementError, OSError):
            continue                      # 不是合法 UTF-8 文本就跳过

        library.scanned.append(path)
        terminals = component_terminals(document)

        for block in document.components:
            wanted = missing.get(block.component_type)

            if wanted is None:
                continue

            info = terminals.get(block.name)
            allowed = set(info.allowed) if info else set()

            if not wanted.issubset(allowed):
                continue                  # 端子证据不全 → 换一个样板

            library.templates[block.component_type] = ComponentTemplate(
                component_type=block.component_type,
                source=path,
                sample=block.name,
                parameters=tuple(block.parameters),
                terminals=tuple(sorted(allowed)),
                terminal_source=info.source if info else "无",
                raw_lines=tuple(block.raw_lines),
            )
            del missing[block.component_type]

    if missing:
        details = ", ".join("%s(端子 %s)" % (component_type, sorted(ports))
                            for component_type, ports in sorted(missing.items()))

        raise TopologyError(
            "找不到可靠的元件模板：%s。已扫描 %d 个真实模型（%s）。"
            "需要该类型元件在这些端子上有真实连线证据；"
            "可用 template_models / template_roots 指定模板模型"
            % (details, len(library.scanned),
               "、".join(path.name for path in library.scanned) or "无"))

    # ---- 写入缓存：只缓存「本次真的扫到了完整证据」的结果 ----
    if use_cache and cache_data is not None and fingerprint and cache_key:

        try:
            template_cache.set_entry(cache_data, cache_key, fingerprint,
                                     _library_to_payload(library))
            template_cache.save(cache_data)

        except Exception:                                      # noqa: BLE001
            pass                     # 落盘失败只影响下次速度，不影响本次结果

    return library



# ---------------------------------------------------------------------------
# BUCK 拓扑定义（元件表 / 坐标布局 / 连接表）
# ---------------------------------------------------------------------------
#
# 教科书 BUCK：
#
#     Vin+ ──[ S1 开关 ]──●──[ L1 ]──●── Vout+
#                         │          │
#                      [ D1 ]        ├── C1
#                         │          ├── R1
#     Vin- ───────────────┴──────────┴── GND
#
# 朝向/镜像只决定 PLECS 里的画法（顺时针：right=0° down=90° left=180° up=270°），
# 电气正确性完全由端子号决定——端子号取自真实模型证据，见模块 docstring。

# (key, 元件类型, 作用, dx, dy, Direction, Flipped)
#
# 间距必须足够大：折点要落在「两端元件符号之外」，而 DCVoltageSource 的
# 端子引线长达 ±100~110、Capacitor 为 -70/+50，所以相邻元件至少留 300 格，
# 否则 L 形折点会压到元件符号上，PLECS 直接报 Cannot create connection
# （V7.1 实测：间距 120 时 7 个端子连接失败，间距 300 后全部通过）。
BUCK_LAYOUT = (
    ("PWM", "PulseGenerator", "PWM 驱动信号源", 200, -100, "right", "off"),
    ("S1", "Mosfet", "主开关（PWM 驱动）", 200, 200, "right", "on"),
    ("L1", "Inductor", "储能电感", 520, 200, "right", "on"),
    ("V_dc", "DCVoltageSource", "输入直流电源", 0, 400, "down", "on"),
    ("D1", "Diode", "续流二极管（阴极朝开关节点）", 400, 600, "up", "on"),
    ("C1", "Capacitor", "输出滤波电容", 700, 600, "down", "on"),
    ("R1", "Resistor", "负载电阻", 1000, 600, "down", "on"),
    ("Vm1", "Voltmeter", "输出电压测量", 1300, 600, "up", "off"),
    ("GND", "Ground", "接地（输入负极参考）", 0, 800, "up", "off"),
    ("OUT", "Output", "顶层输出（供仿真取波形）", 1600, 600, "right", "off"),
)

# 生成时不需要的元件（可关掉接地 / 测量）
OPTIONAL_KEYS = {"GND": "add_ground", "Vm1": "add_measurement",
                 "OUT": "add_measurement"}

# (网络名, A 元件 key, A 端子, B 元件 key, B 端子, 连线类型)
BUCK_LINKS = (
    # 输入正极 → 开关漏极
    ("VIN_P", "V_dc", 1, "S1", 1, ELECTRICAL_WIRE_TYPE),
    # 开关节点：开关源极 → 电感、→ 续流二极管阴极
    ("SW", "S1", 2, "L1", 1, ELECTRICAL_WIRE_TYPE),
    ("SW", "S1", 2, "D1", 2, ELECTRICAL_WIRE_TYPE),
    # 输入负极 / 回流母线：二极管阳极、电容下片、负载下端、地
    ("VIN_N", "V_dc", 2, "D1", 1, ELECTRICAL_WIRE_TYPE),
    ("VIN_N", "D1", 1, "C1", 2, ELECTRICAL_WIRE_TYPE),
    ("VIN_N", "C1", 2, "R1", 2, ELECTRICAL_WIRE_TYPE),
    ("VIN_N", "R1", 2, "Vm1", 2, ELECTRICAL_WIRE_TYPE),
    ("VIN_N", "V_dc", 2, "GND", 1, ELECTRICAL_WIRE_TYPE),
    # 输出正极：电感 → 电容上片 / 负载上端 / 电压表
    ("VOUT", "L1", 2, "C1", 1, ELECTRICAL_WIRE_TYPE),
    ("VOUT", "C1", 1, "R1", 1, ELECTRICAL_WIRE_TYPE),
    ("VOUT", "R1", 1, "Vm1", 1, ELECTRICAL_WIRE_TYPE),
    # PWM → 开关栅极（信号线）
    ("GATE", "PWM", 1, "S1", 3, SIGNAL_WIRE_TYPE),
    # 电压表信号 → 顶层输出（信号线）
    ("VOUT_SIGNAL", "Vm1", 3, "OUT", 1, SIGNAL_WIRE_TYPE),
)

# 期望的电气网络（写成 (key, 端子) 集合，用于生成后自证）
BUCK_ELECTRICAL_NETS = {
    "VIN_P": (("V_dc", 1), ("S1", 1)),
    "SW": (("S1", 2), ("D1", 2), ("L1", 1)),
    "VIN_N": (("V_dc", 2), ("D1", 1), ("C1", 2), ("R1", 2), ("Vm1", 2),
              ("GND", 1)),
    "VOUT": (("L1", 2), ("C1", 1), ("R1", 1), ("Vm1", 1)),
}


@dataclass(frozen=True)
class PlacedPart:
    """一个待放置的元件（逻辑名 + 真实元件名 + 类型 + 坐标 + 参数）。"""

    key: str
    name: str
    component_type: str
    role: str
    x: int
    y: int
    direction: str
    flipped: str
    parameters: tuple = ()            # ((Variable, 值文本), ...)

    def parameter_dict(self) -> dict:
        return {name: value for name, value in self.parameters}

    def as_dict(self) -> dict:
        return {
            "key": self.key, "name": self.name,
            "type": self.component_type, "role": self.role,
            "position": [self.x, self.y],
            "direction": self.direction, "flipped": self.flipped,
            "parameters": self.parameter_dict(),
        }

    def describe(self) -> str:
        params = ", ".join("%s=%s" % pair for pair in self.parameters) or "无参数"

        return ("%s(%s) @(%d, %d) %s/%s %s —— %s"
                % (self.name, self.component_type, self.x, self.y,
                   self.direction, self.flipped, params, self.role))


@dataclass(frozen=True)
class LinkSpec:
    """一条待写入的连接（逻辑名 + 端子号 + 连线类型 + 走线折点）。"""

    net: str
    src_key: str
    src_port: int
    dst_key: str
    dst_port: int
    wire_type: str
    waypoints: tuple = ()

    def as_request(self, names: dict) -> dict:
        """转成 component_wirer 的连线请求（用真实元件名）。"""

        return {
            "component_a": names[self.src_key], "port_a": self.src_port,
            "component_b": names[self.dst_key], "port_b": self.dst_port,
            "wire_type": self.wire_type,
            "waypoints": list(self.waypoints),
        }

    def describe(self, names: dict) -> str:
        route = ("，折点 %s" % [list(point) for point in self.waypoints]
                 if self.waypoints else "")

        return "%s:%d — %s:%d（%s%s）" % (names[self.src_key], self.src_port,
                                         names[self.dst_key], self.dst_port,
                                         self.wire_type, route)



@dataclass
class BuckDesign:
    """一张 BUCK 电路的设计图纸（纯数据，未写盘）。"""

    parts: list
    links: list
    nets: dict
    origin: tuple
    parameters: dict
    templates: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)

    def names(self) -> dict:
        return {part.key: part.name for part in self.parts}

    def part(self, key: str) -> PlacedPart:
        for part in self.parts:
            if part.key == key:
                return part

        raise TopologyError("设计里没有元件 %s（现有：%s）"
                            % (key, ", ".join(sorted(self.names()))))

    def links_of(self, wire_type: str = None) -> list:
        return [link for link in self.links
                if wire_type is None or link.wire_type == wire_type]

    def describe(self) -> str:
        names = self.names()
        lines = ["BUCK 设计（%d 个元件、%d 条连接、原点 %s）："
                 % (len(self.parts), len(self.links), list(self.origin))]

        for part in self.parts:
            lines.append("  " + part.describe())

        lines.append("  电气连接：")

        for link in self.links_of(ELECTRICAL_WIRE_TYPE):
            lines.append("    [%s] %s" % (link.net, link.describe(names)))

        lines.append("  信号连接：")

        for link in self.links_of(SIGNAL_WIRE_TYPE):
            lines.append("    [%s] %s" % (link.net, link.describe(names)))

        for note in self.notes:
            lines.append("  说明：" + note)

        return "\n".join(lines)

    def as_dict(self) -> dict:
        names = self.names()

        return {
            "origin": list(self.origin),
            "parameters": dict(self.parameters),
            "components": [part.as_dict() for part in self.parts],
            "connections": [{"net": link.net,
                             "from": [names[link.src_key], link.src_port],
                             "to": [names[link.dst_key], link.dst_port],
                             "type": link.wire_type}
                            for link in self.links],
            "nets": {net: [[names[key], port] for key, port in terminals]
                     for net, terminals in self.nets.items()},
            "templates": dict(self.templates),
            "notes": list(self.notes),
        }

    def requests(self, names: dict) -> list:
        """把 `nets` 摊成「一个根端子 + Branch 树」的连线请求。

        **PLECS 里同一个端子只能被一条 Connection 引用**：V7.1 端到端实测中，
        BUCK 有 7 个端子被写进了两条 Connection，载入后 PLECS 全部报
        `Cannot create connection to terminal N of <元件>`——7 个错误、7 个
        被重复引用的端子，一一对应。真实模型（`BUCK.plecs`）里这类多路节点
        一律写成「一个 Connection + 若干 `Branch`」，本方法照此组织：

          * 网络里第一个端子当根（`SrcComponent/SrcTerminal`）；
          * 第二个端子当主目标（`DstComponent/DstTerminal`）；
          * 其余端子全部降为 `Branch`。

        折点：主干用 `_route_points`（从根到主目标的 L 形），分支一律从
        **主干终点**出发用 `_route_from` 现算——与 `component_wirer` 平铺渲染
        的语义严格一致。`chain` 因此必须为 False（链式要求折点是串联前缀）。

        V8.1 修正：早先这里用 `_relative_points(trunk, 从根到分支的完整路径)`
        剥前缀，等于「按根元件算的 L 形拐点」直接接在主干终点后面，
        `BUCK_S1:2 → BUCK_D1:2` 于是成了 `(460,300) → (300,700)` 的斜线
        （lint R5/error）。`routing.route_from` 的文档里记着同一类反例，
        通用搭建早已改掉，这里漏改了。
        """

        positions = {part.key: (part.x, part.y) for part in self.parts}
        directions = {part.key: part.direction for part in self.parts}
        kinds: dict = {}

        for link in self.links:
            kinds.setdefault(link.net, link.wire_type)

        requests = []

        for net, terminals in self.nets.items():
            if len(terminals) < 2:
                continue

            root_key, root_port = terminals[0]
            main_key, main_port = terminals[1]
            wire_type = kinds.get(net, ELECTRICAL_WIRE_TYPE)
            trunk = _route_points(positions, directions, root_key, main_key)
            parent = trunk[-1] if trunk else positions[root_key]
            branches = []

            for key, port in terminals[2:]:
                branches.append((names[key], port,
                                 _route_from(parent, positions, directions,
                                             key)))

            requests.append({
                "component_a": names[root_key], "port_a": root_port,
                "component_b": names[main_key], "port_b": main_port,
                "waypoints": trunk, "wire_type": wire_type,
                "branches": branches,
                # 平铺渲染：每个 Branch 都从主干终点各自出发，折点就是这么算的。
                # 曾经这里写 True（链式），但链式要求折点是串联前缀，
                # 与 route_from 的语义冲突，会被当成前缀拼出斜线（见方法说明）。
                "chain": False,
            })

        return requests


def _relative_points(trunk: tuple, route: tuple) -> tuple:
    """把「从根端子出发的完整折线」换算成「从主干终点出发的分支折线」。

    实现见 `routing.relative_points`（与通用搭建共用同一份算法）。

    注意：只有折点确实是「从根出发的完整前缀」时才成立。分支不是这么算的，
    分支要 `_route_from(parent, ...)`（见 `circuit_builder` 与 `routing` 的说明）。
    """

    return relative_points(trunk, route)


def _route_from(point: tuple, positions: dict, directions: dict,
                dst_key: str) -> tuple:
    """从**指定父点**（主干终点）到 `dst_key` 的正交折线。

    实现见 `routing.route_from`：这个才是分支接入的正确算法——PLECS 的
    `Branch.Points` 是从父级终点继续走的，所以每一枝只写自己那一段。
    """

    return route_from(point, positions, directions, dst_key)


def _buck_parameters(vin, L, C, R_load, fsw, duty, mosfet_ron, diode_ron,
                     diode_vf) -> dict:
    """按输入参数生成每个元件的参数表（参数名全部来自真实模板）。"""

    return {
        "V_dc": (("V", _num(vin)),),
        "S1": (("Ron", _num(mosfet_ron)),),
        "D1": (("Vf", _num(diode_vf)), ("Ron", _num(diode_ron))),
        "L1": (("L", _num(L)),),
        "C1": (("C", _num(C)),),
        "R1": (("R", _num(R_load)),),
        "PWM": (("Hi", "1"), ("Lo", "0"), ("f", _num(fsw)),
                ("DutyCycle", _num(duty)), ("Delay", "0")),
        "Vm1": (),
        "GND": (),
        "OUT": (),
    }


# 元件符号（含端子引线）的包围盒半尺寸由 routing 提供：`BOX_HALF_VERTICAL` /
# `BOX_HALF_HORIZONTAL`。数据来源见 routing.py 的常量注释。


def _outside_symbols(point: tuple, positions: dict, directions: dict) -> bool:
    """折点是否落在**所有**元件符号（含端子引线）之外。

    实现见 `routing.outside_symbols`。注意这里**不排除**连线两端的元件：
    折点压在端点元件的符号或端子上，PLECS 就会报
    `Cannot create connection to terminal N`。
    """

    return outside_symbols(point, positions, directions)


def _route_points(positions: dict, directions: dict,
                  src_key: str, dst_key: str) -> tuple:
    """给一条连线挑折点，同时满足正交与不压符号两个约束。

    实现见 `routing.route_points`（与通用搭建共用同一份算法）。
    这里把错误类型换成 `TopologyError`，保持 `build_buck` 的异常契约不变。
    """

    return route_points(positions, directions, src_key, dst_key,
                        error=TopologyError)


def plan_buck(vin, L, C, R_load, fsw=20000.0, duty=0.5, *, library,
              existing_names=(), origin=None, prefix: str = DEFAULT_PREFIX,
              mosfet_ron=0.01, diode_ron=0.01, diode_vf=0.0,
              add_ground: bool = True,
              add_measurement: bool = True) -> BuckDesign:
    """规划一张 BUCK 电路（元件名/坐标/参数/连接），不写任何文件。

    参数
    ----
    vin, L, C, R_load  输入电压(V) / 电感(H) / 电容(F) / 负载(Ω)，都必须 > 0
    fsw, duty          开关频率(Hz)、占空比(0~1)；本次是开环固定占空比
    library            模板库（mine_templates 的返回值），类型/端子号由它背书
    existing_names     目标模型里已占用的元件名（自动改名避让）
    origin             布局左上角坐标（会按网格对齐）
    add_ground         是否放接地元件（输入负极）
    add_measurement    是否放电压表 + 顶层 Output（用于仿真取输出波形）
    """

    vin = _positive(vin, "vin")
    L = _positive(L, "L")
    C = _positive(C, "C")
    R_load = _positive(R_load, "R_load")
    fsw = _positive(fsw, "fsw")
    duty = _finite_number(duty, "duty")
    mosfet_ron = _finite_number(mosfet_ron, "mosfet_ron")
    diode_ron = _finite_number(diode_ron, "diode_ron")
    diode_vf = _finite_number(diode_vf, "diode_vf")

    if not 0 < duty < 1:
        raise TopologyError("duty 必须在 (0, 1) 开区间内，收到 %r" % duty)

    if mosfet_ron < 0 or diode_ron < 0 or diode_vf < 0:
        raise TopologyError("mosfet_ron / diode_ron / diode_vf 不能为负")

    if not isinstance(library, TemplateLibrary):
        raise TopologyError("library 必须是 mine_templates 返回的 TemplateLibrary")

    if origin is None:
        origin = (MARGIN, MARGIN)

    origin = (_snap(origin[0], "origin.x"), _snap(origin[1], "origin.y"))
    switches = {"add_ground": bool(add_ground),
                "add_measurement": bool(add_measurement)}
    disabled = {key for key, flag_name in OPTIONAL_KEYS.items()
                if not switches[flag_name]}

    parameters = _buck_parameters(vin, L, C, R_load, fsw, duty, mosfet_ron,
                                  diode_ron, diode_vf)
    taken = list(existing_names or ())
    parts: list = []

    for key, component_type, role, dx, dy, direction, flipped in BUCK_LAYOUT:
        if key in disabled:
            continue

        name = unique_name(taken, "%s_%s" % (prefix, key))
        taken.append(name)
        parts.append(PlacedPart(
            key=key, name=name, component_type=component_type, role=role,
            x=_snap(origin[0] + dx, "x"), y=_snap(origin[1] + dy, "y"),
            direction=direction, flipped=flipped,
            parameters=parameters.get(key, ()),
        ))

    links = []
    positions = {part.key: (part.x, part.y) for part in parts}
    directions = {part.key: part.direction for part in parts}

    for net, src_key, src_port, dst_key, dst_port, wire_type in BUCK_LINKS:
        if src_key in disabled or dst_key in disabled:
            continue

        links.append(LinkSpec(
            net=net, src_key=src_key, src_port=src_port, dst_key=dst_key,
            dst_port=dst_port, wire_type=wire_type,
            waypoints=_route_points(positions, directions, src_key, dst_key)))

    nets: dict = {}

    for link in links:
        terminals = nets.setdefault(link.net, [])

        for terminal in ((link.src_key, link.src_port),
                         (link.dst_key, link.dst_port)):
            if terminal not in terminals:
                terminals.append(terminal)

    _check_against_library(library, parts, links)

    notes = ["元件模板全部取自真实模型（见 templates），端子号有连线证据背书",
             "走线用正交折线：折点钉在「与起点共 x、与终点共 y」（或反之）的位置，"
             "实测真实模型里全部折点都满足此共线规律；斜向悬空折点会被 PLECS "
             "拒绝（Cannot create connection）"]

    if add_ground:
        notes.append("接地元件接在输入负极（回流母线）上")

    if add_measurement:
        notes.append("电压表并接在输出端，信号送顶层 Output，可用于仿真取 Vout")

    return BuckDesign(
        parts=parts, links=links, nets=nets, origin=origin,
        parameters={"vin": vin, "L": L, "C": C, "R_load": R_load,
                    "fsw": fsw, "duty": duty, "mosfet_ron": mosfet_ron,
                    "diode_ron": diode_ron, "diode_vf": diode_vf},
        templates={part.component_type: "%s / %s"
                   % (library.templates[part.component_type].source.name,
                      library.templates[part.component_type].sample)
                   for part in parts},
        notes=notes)


def _check_against_library(library: TemplateLibrary, parts, links) -> None:
    """生成前把「类型 / 端子号 / 参数名」全部对一遍证据库，缺一项就报错。"""

    used_ports: dict = {}

    for link in links:
        used_ports.setdefault(link.src_key, set()).add(link.src_port)
        used_ports.setdefault(link.dst_key, set()).add(link.dst_port)

    for part in parts:
        ports = sorted(used_ports.get(part.key, ()))
        library.require_terminals(part.component_type, ports)
        library.require_parameters(part.component_type,
                                   part.parameter_dict().keys())



# ---------------------------------------------------------------------------
# 写入：元件块渲染（沿用 component_placer 的字段打补丁）→ 临时文件 → 连线
# ---------------------------------------------------------------------------

def _render_part(template: ComponentTemplate, part: PlacedPart) -> ComponentBlock:
    """按模板原文渲染一个新元件块（只改类型/名称/坐标/朝向与参数值）。"""

    raw = list(template.raw_lines)

    if not raw:
        raise TopologyError("%s(%s) 的模板没有原文可复用（来源 %s / %s）"
                            % (part.name, part.component_type,
                               template.source.name, template.sample))

    _ensure_direct_field(raw, "Type", part.component_type)
    _ensure_direct_field(raw, "Name", _quote(part.name))
    _ensure_direct_field(raw, "Show", DEFAULT_SHOW)
    _ensure_direct_field(raw, "Position", "[%d, %d]" % (part.x, part.y))
    _ensure_direct_field(raw, "Direction", part.direction)
    _ensure_direct_field(raw, "Flipped", part.flipped)

    for variable, value in part.parameters:
        if not _patch_parameter_value(raw, variable, value):
            raise TopologyError("%s(%s) 的模板里没有参数 %r（模板参数：%s）"
                                % (part.name, part.component_type, variable,
                                   template.parameter_names() or "无"))

    merged = template.default_parameters()
    merged.update(dict(part.parameters))
    label_position = _component_fields(raw).get("LabelPosition", "east")

    return ComponentBlock(
        component_type=part.component_type, name=part.name,
        position=(part.x, part.y), direction=part.direction,
        flipped=part.flipped, show=DEFAULT_SHOW,
        label_position=label_position,
        parameters=list(merged.items()), raw_lines=raw,
    )


def _schematic_insert_index(document: PlecsDocument) -> int:
    """新元件块的插入位置：**第一条 Connection 之前**。

    两个坑：
    1. `PlecsDocument.insert_index()` 优先取「第一条 Connection」，模型里没有连线时
       退化成根块的 `}`，会把元件插到 Schematic 之外（空画布模型会踩到，
       PLECS 会当没这些元件）——所以这里改成「Schematic 收尾 `}`」。
    2. 实测（V5.2）PLECS **不会读取排在 Connection 之后的 Component**：
       元件块必须排在所有连线之前，否则 plecs.get 里查不到这些元件。
    """

    start = -1

    for index, line in enumerate(document.lines):
        if line.strip() == "%s {" % SCHEMATIC_BLOCK:
            start = index

            break

    if start < 0:
        raise TopologyError("模型结构异常：%s 里找不到 Schematic 块，无法插入元件"
                            % document.path.name)

    stop = _block_end(document.lines, start, len(document.lines))

    for index in range(start, stop):
        if document.lines[index].strip() == "Connection {":
            return index

    return stop


def _blank_schematic_lines(lines: list) -> list:
    """去掉画布内容：Schematic 内的 `Component`/`Connection` 块 + 根级端口声明。

    生成「只含新电路的干净模型」时用（`build_buck(blank_canvas=True)`）。
    根设置（Opts / SolverOpts / 采样参数 …）与 `Schematic { }` 外壳都保留，
    所以模型仍然是一个合法的 PLECS 模型，只是画布是空的。
    """

    strippable = ("Component {", "Connection {", "Terminal {")
    kept: list = []
    index = 0

    while index < len(lines):
        if lines[index].strip() in strippable:
            depth = len(lines[index]) - len(lines[index].lstrip())
            end = index

            while end < len(lines):
                if (lines[end].strip() == "}"
                        and len(lines[end]) - len(lines[end].lstrip()) == depth):
                    break

                end += 1

            index = end + 1
            continue

        kept.append(lines[index])
        index += 1

    return kept


def _stage(document: PlecsDocument, staged_path: Path, blocks: list,
           model_name: str, blank_canvas: bool = False) -> Path:
    """把渲染好的元件块插进内存副本并另存到临时文件（不碰输入模型）。

    `blank_canvas=True` 时先清空画布内容，生成「只含新电路」的模型——新电路直接
    落在画布左上角，PLECS 打开就能看到（PLECS 的打开视图固定在画布左上角，
    新电路追加到已有内容下方时必须滚动才能看到）。
    """

    original = document.lines
    lines = _blank_schematic_lines(original) if blank_canvas else list(original)
    document.lines = lines

    rendered: list = []

    for block in blocks:
        rendered.extend(block.render())

    insert_at = _schematic_insert_index(document)
    lines = list(lines)
    lines[insert_at:insert_at] = rendered
    document.lines = lines

    try:
        path = document.save(staged_path, [], model_name=model_name,
                             overwrite=True)

    except PlacementError as exc:
        raise TopologyError("写入临时模型失败：%s" % exc) from exc

    finally:
        document.lines = original           # 保持文档对象的只读语义

    return path


_NAME_BASE64_RE = re.compile(r"^\s*Name\s+base64\s+\"")
_NAME_RE = re.compile(r"^(\s*)Name\b")


def _ensure_plain_name(source_lines: list, path: Path, model_name: str) -> None:
    """根 Name 的写法跟随源文件。

    `PlecsDocument.save(model_name=...)` 一律写 `Name base64 "..."`；
    但有些模型（如 PLECS 自带例子 vector_circuit.plecs）用的是纯文本
    `Name "..."`，此时 base64 串会被 PLECS 当成**字面名字**，
    所以要按源文件的写法把名字改成纯文本。
    """

    for line in source_lines:
        if _NAME_RE.match(line):
            if not _NAME_BASE64_RE.match(line):
                raw = path.read_bytes()
                bom = raw.startswith(b"\xef\xbb\xbf")
                lines = path.read_text(encoding="utf-8-sig").split("\n")

                for index, text in enumerate(lines):
                    match = _NAME_RE.match(text)

                    if match:
                        lines[index] = _format_field("Name", _quote(model_name),
                                                     len(match.group(1)))
                        break

                body = "\n".join(lines)
                path.write_text(("\ufeff" if bom else "") + body,
                                encoding="utf-8")

            return



_TERMINAL_OUTPUT_RE = re.compile(r"^\s*Type\s+Output\s*$", re.M)
_TERMINAL_INDEX_RE = re.compile(r'^\s*Index\s+"(\d+)"\s*$', re.M)
# Output **元件**的端口号写在参数里（根级 `Terminal {}` 才是顶层字段）：
#   Parameter { Variable "Index"  Value "1" }
_COMPONENT_INDEX_RE = re.compile(r'Variable\s+"Index"\s+Value\s+"(\d+)"')


def _output_port_indices(document) -> list:
    """顶层 Schematic 里 Output 元件声明的端口号（去重，保持出现顺序）。"""

    wanted: list = []

    for block in document.components:
        body = "\n".join(document.lines[block.start_line:block.end_line + 1])

        if not _TERMINAL_OUTPUT_RE.search(body):
            continue

        match = _COMPONENT_INDEX_RE.search(body)

        if match is None or match.group(1) in wanted:
            continue

        wanted.append(match.group(1))

    return wanted


def _root_terminal_indices(document) -> list:
    """根级 `Terminal { Type Output }` 已经声明过的端口号。"""

    source = document.lines
    schematic_at = len(source)

    for index, line in enumerate(source):
        if line.strip() == "%s {" % SCHEMATIC_BLOCK:
            schematic_at = index

            break

    found: list = []
    index = 0

    while index < schematic_at:
        if source[index].strip() == "Terminal {":
            stop = _block_end(source, index, schematic_at)
            body = "\n".join(source[index:stop])

            if _TERMINAL_OUTPUT_RE.search(body):
                match = _TERMINAL_INDEX_RE.search(body)

                if match and match.group(1) not in found:
                    found.append(match.group(1))

            index = stop + 1
            continue

        index += 1

    return found


def _declare_output_terminals(path: Path) -> list:
    """在根级补齐 `Terminal { Type Output }` 声明，返回本次新增的端口号。

    PLECS 只对**根级声明过**的 Output 端口返回仿真数据：模型里放了 Output
    元件却没有对应声明时，`plecs.simulate` 既不报错也不返回曲线
    （Time/Values 全空），波形端只会看到「仿真成功但没有数据」。
    幂等：已声明过的端口不会重复写。
    """

    document = PlecsDocument.load(path)
    wanted = _output_port_indices(document)

    if not wanted:
        return []

    missing = [index for index in wanted
               if index not in _root_terminal_indices(document)]

    if not missing:
        return []

    schematic_at = next((index for index, line in enumerate(document.lines)
                         if line.strip() == "%s {" % SCHEMATIC_BLOCK), None)

    if schematic_at is None:
        raise TopologyError("模型结构异常：%s 里找不到 Schematic 块，无法声明端口"
                            % path.name)

    rendered: list = []

    for port in missing:
        rendered.extend(["  Terminal {", "    Type          Output",
                         '    Index         "%s"' % port, "  }"])

    raw = path.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    lines = path.read_text(encoding="utf-8-sig").split("\n")
    lines[schematic_at:schematic_at] = rendered
    path.write_text(("\ufeff" if bom else "") + "\n".join(lines),
                    encoding="utf-8")

    return missing


_CANVAS_LOCATION_RE = re.compile(
    r"^    Location\s+\[(-?\d+), (-?\d+); (-?\d+), (-?\d+)\]\s*$")

# 新电路与画布边缘之间留的空白
CANVAS_MARGIN = 260


def _canvas_viewport(document) -> "tuple | None":
    """Schematic 的可见范围 `(left, top, right, bottom)`；读不到返回 None。

    只看 4 空格缩进的那一行——Scope 元件内部也有同名的 `Location` 字段
    （6 空格缩进），不能混淆。
    """

    for line in document.lines:
        match = _CANVAS_LOCATION_RE.match(line)

        if match:
            return tuple(int(match.group(index)) for index in range(1, 5))

    return None


def _frame_canvas(path: Path, positions, *, fit_content: bool = False) -> bool:
    """把画布范围扩到**本次生成的电路**之外，返回是否改动过。

    生成器按 `_suggest_origin` 把新电路排在已有内容**下方**，可能落在输入模型
    的画布范围之外——那样连滚动条都到不了，人会以为「什么都没生成」。

    注意只能扩右下角：实测（3 组对照）PLECS 打开模型时视图起点**恒为画布左上
    角**，改 `Location` 的左上角或把元件挪到负坐标都不会让视图跟过去；而把左上
    角往上/往右收反而可能让原有内容超出画布范围。所以这里左/上保持原值，
    右/下取 max(原值, 新电路 + 边距)。幂等，不碰 `ZoomFactor`。

    `fit_content=True`（画布内容就是新电路时）才允许把左/上也收到新电路外沿，
    否则新电路顶部可能被视口上边界切掉。
    """

    if not positions:
        return False

    document = PlecsDocument.load(path)
    viewport = _canvas_viewport(document)

    if viewport is None:
        return False

    left, top, right, bottom = viewport
    min_x = min(x for x, _ in positions)
    min_y = min(y for _, y in positions)

    if fit_content:
        left = max(0, min(left, min_x - CANVAS_MARGIN))
        top = max(0, min(top, min_y - CANVAS_MARGIN))

    framed = (left, top,
              max(right, max(x for x, _ in positions) + CANVAS_MARGIN),
              max(bottom, max(y for _, y in positions) + CANVAS_MARGIN))

    if framed == viewport:
        return False

    raw = path.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    lines = path.read_text(encoding="utf-8-sig").split("\n")

    for index, line in enumerate(lines):
        if _CANVAS_LOCATION_RE.match(line):
            lines[index] = "    Location      [%d, %d; %d, %d]" % framed

            break

    path.write_text(("\ufeff" if bom else "") + "\n".join(lines),
                    encoding="utf-8")

    return True


# ---------------------------------------------------------------------------
# 结果对象与自证（写完必须能重新读出来核对）
# ---------------------------------------------------------------------------

@dataclass
class BuckBuild:
    """一次 BUCK 生成的结果（元件 + 连线 + 自证记录）。"""

    output_path: Path
    model_name: str
    design: BuckDesign
    components: list
    wires: list
    checks: list = field(default_factory=list)      # [(项目, 是否通过, 说明)]
    notes: list = field(default_factory=list)
    library: TemplateLibrary = None

    def ok(self) -> bool:
        return all(passed for _, passed, _ in self.checks)

    def check_text(self) -> str:
        return "\n".join("  [%s] %s%s" % ("通过" if passed else "失败", label,
                                         ("：" + detail) if detail else "")
                         for label, passed, detail in self.checks)

    def describe(self) -> str:
        lines = ["BUCK 已生成：%s（模型 %s）"
                 % (self.output_path.name, self.model_name),
                 "  元件 %d 个、连线 %d 条（电气 %d / 信号 %d）"
                 % (len(self.components), len(self.wires),
                    len(self.design.links_of(ELECTRICAL_WIRE_TYPE)),
                    len(self.design.links_of(SIGNAL_WIRE_TYPE)))]

        for component in self.components:
            lines.append("  " + component.describe())

        lines.append("  自证：")

        for label, passed, detail in self.checks:
            lines.append("    [%s] %s%s" % ("OK" if passed else "NG", label,
                                           ("：" + detail) if detail else ""))

        for note in self.notes:
            lines.append("  说明：" + note)

        return "\n".join(lines)

    def as_dict(self) -> dict:
        return {
            "output_path": str(self.output_path),
            "model_name": self.model_name,
            "design": self.design.as_dict(),
            "checks": [{"item": label, "ok": passed, "detail": detail}
                       for label, passed, detail in self.checks],
            "notes": list(self.notes),
        }


def _component_signature(block) -> tuple:
    return (block.component_type, tuple(block.position), block.direction,
            block.flipped, tuple(block.parameters))


def _connection_signatures(document) -> list:
    return sorted((connection["type"], connection["src"],
                   connection["src_terminal"], link["to"],
                   link["to_terminal"], tuple(tuple(point)
                                              for point in link["points"]))
                  for connection in document.connections
                  for link in connection["links"])


def _header_lines(document) -> list:
    """根块里 `Schematic` 之前的设置行（不含模型 Name 与 Output 端口声明）。

    `Terminal { Type Output }` 是本次生成会主动补的端口声明（见
    `_declare_output_terminals`），不参与「根设置未被改动」的对比。
    """

    source = document.lines
    schematic_at = len(source)

    for index, line in enumerate(source):
        if line.strip() == "%s {" % SCHEMATIC_BLOCK:
            schematic_at = index

            break

    lines: list = []
    index = 0

    while index < schematic_at:
        if source[index].strip() == "Terminal {":
            index = _block_end(source, index, schematic_at) + 1
            continue

        if not source[index].strip().startswith("Name "):
            lines.append(source[index])

        index += 1

    return lines


def _nets_within(document, names) -> list:
    """只保留「属于本次新增元件」的电气网络，按端子集合返回。"""

    wanted = set(names)
    groups: list = []

    for net in electrical_nets(document, wire_type=ELECTRICAL_WIRE_TYPE):
        terminals = {(component, port)
                     for component, port in net["terminals"]
                     if component in wanted}

        if len(terminals) > 1:
            groups.append(frozenset(terminals))

    return sorted(groups, key=lambda item: sorted(item))


def _expected_nets(design: BuckDesign) -> list:
    """设计侧期望的电气网络：**关掉的选装元件不参与**。

    静态表 `BUCK_ELECTRICAL_NETS` 里带着可选元件（Vm1 / GND），
    `add_measurement=False` 或 `add_ground=False` 时必须按设计里真实存在的
    元件过滤，否则 `names[key]` 会 KeyError（V5.2 实测：这两个开关一关就崩）。
    """

    names = design.names()
    groups = []

    for terminals in BUCK_ELECTRICAL_NETS.values():
        kept = frozenset((names[key], port) for key, port in terminals
                         if key in names)

        if len(kept) > 1:
            groups.append(kept)

    return sorted(groups, key=lambda item: sorted(item))


def _verify_build(document_before, target: Path, design: BuckDesign,
                  blank_canvas: bool = False) -> list:
    """回读生成的文件，逐项核对；不合格直接抛错（不留半成品）。

    `blank_canvas=True` 时第 5/6 项换成「画布已清空」（要求原有内容一个不剩）。
    """

    after = PlecsDocument.load(target)
    names = design.names()
    checks: list = []

    def record(label: str, ok: bool, detail: str = "") -> None:
        checks.append((label, bool(ok), detail))

    # 1) 元件清单 / 类型 / 坐标 / 朝向
    missing = [part.name for part in design.parts
               if part.name not in after.by_name]
    record("元件齐全", not missing,
           "缺 %s" % missing if missing else
           "%d 个元件全部就位" % len(design.parts))

    wrong = []

    for part in design.parts:
        block = after.by_name.get(part.name)

        if block is None:
            continue

        if block.component_type != part.component_type:
            wrong.append("%s 类型是 %s，期望 %s"
                         % (part.name, block.component_type,
                            part.component_type))

        elif tuple(block.position) != (part.x, part.y):
            wrong.append("%s 坐标是 %s，期望 (%d, %d)"
                         % (part.name, block.position, part.x, part.y))

        elif (block.direction, block.flipped) != (part.direction,
                                                  part.flipped):
            wrong.append("%s 朝向是 %s/%s，期望 %s/%s"
                         % (part.name, block.direction, block.flipped,
                            part.direction, part.flipped))

    record("类型/坐标/朝向", not wrong, "；".join(wrong))

    # 2) 参数值
    bad_params = []

    for part in design.parts:
        block = after.by_name.get(part.name)

        if block is None:
            continue

        for variable, value in part.parameters:
            actual = block.parameter(variable)

            if actual is None or str(actual).strip() != str(value).strip():
                bad_params.append("%s.%s=%r（期望 %r）"
                                  % (part.name, variable, actual, value))

    record("参数值", not bad_params, "；".join(bad_params))

    # 3) 连接：PLECS 一个端子只能被一条 Connection 引用，多路节点走 Branch 树，
    #    所以「逐对比较端子对」没有意义；这里核对每个端子的被引用次数与设计一致，
    #    且都恰好一次——次数 > 1 就是 PLECS 报 Cannot create connection 的直接原因。
    ours = set(names.values())
    expected_usage: dict = {}

    # 设计侧按「电气/信号网络」统计：每个端子在一个网络里只出现一次，
    # 落盘时该网络写成一个 Connection（其余目标走 Branch），所以期望次数恒为 1。
    for net, terminals in design.nets.items():
        for key, port in terminals:
            terminal = (names[key], port)
            expected_usage[terminal] = expected_usage.get(terminal, 0) + 1

    actual_usage: dict = {}

    for connection in after.connections:
        src = connection["src"]

        if src in ours and connection["src_terminal"] is not None:
            terminal = (src, connection["src_terminal"])
            actual_usage[terminal] = actual_usage.get(terminal, 0) + 1

        for link in connection["links"]:
            dst = link["to"]

            if dst in ours and link["to_terminal"] is not None:
                terminal = (dst, link["to_terminal"])
                actual_usage[terminal] = actual_usage.get(terminal, 0) + 1

    problems = []

    for terminal, count in sorted(expected_usage.items()):
        actual_count = actual_usage.get(terminal, 0)

        if actual_count != count:
            problems.append("%s:%d 期望连 %d 次，实际 %d 次"
                            % (terminal[0], terminal[1], count, actual_count))

    for terminal in sorted(actual_usage):
        if terminal not in expected_usage:
            problems.append("多出 %s:%d" % terminal)

    record("连接齐全", not problems,
           "；".join(problems) if problems else
           "%d 个端子的连接次数与设计一致（电气 %d 条 / 信号 %d 条）"
           % (len(expected_usage),
              len(design.links_of(ELECTRICAL_WIRE_TYPE)),
              len(design.links_of(SIGNAL_WIRE_TYPE))))

    reused = ["%s:%d" % terminal for terminal, count in actual_usage.items()
              if count > 1]
    record("端子唯一引用", not reused,
           ("被重复引用：%s" % "、".join(sorted(reused))) if reused else
           "每个端子只被一条 Connection 引用（PLECS 的硬性要求）")

    # 4) 电气网络：按端子字段做并查集，必须与设计逐网相同
    actual = _nets_within(after, names.values())
    expected = _expected_nets(design)
    record("电气网络", actual == expected,
           "实际 %s；期望 %s" % (_format_nets(actual), _format_nets(expected)))

    if blank_canvas:
        # 5) blank_canvas 模式：原有内容应当**一个都不剩**（只有新电路）
        survivors = [block.name for block in document_before.components
                     if block.name in after.by_name]
        record("画布已清空", not survivors,
               ("残留：%s" % "、".join(survivors[:5])) if survivors else
               "已清空原有 %d 个元件 / %d 条连线，只保留新电路"
               % (len(document_before.components),
                  len(document_before.connections)))
    else:
        # 5) 输入模型原有元件必须原样保留
        changed = []

        for block in document_before.components:
            other = after.by_name.get(block.name)

            if other is None:
                changed.append("%s 丢失" % block.name)

            elif _component_signature(other) != _component_signature(block):
                changed.append("%s 被改动" % block.name)

        record("原模型元件", not changed,
               "；".join(changed) if changed else
               "%d 个原有元件原样保留" % len(document_before.components))

        # 6) 输入模型原有连线必须原样保留
        leftover = Counter(_connection_signatures(document_before)) \
            - Counter(_connection_signatures(after))
        record("原模型连线", not leftover,
               "变化 %d 条" % sum(leftover.values()) if leftover else
               "%d 条原有连线原样保留" % len(document_before.connections))

    # 7) 根设置（含 Schematic 之后的尾部）除模型 Name 外不变
    record("模型设置", _root_lines(document_before) == _root_lines(after),
           "仿真参数与 Schematic 之外的设置行应与输入模型一致")

    # 8) 顶层 Output 端口必须在根级声明，否则 XML-RPC 仿真拿不到波形数据
    wanted_ports = _output_port_indices(after)
    declared_ports = _root_terminal_indices(after)
    undeclared = [port for port in wanted_ports if port not in declared_ports]
    record("Output 端口声明", not undeclared,
           ("未声明：%s（plecs.simulate 会返回空波形）" % "、".join(undeclared))
           if undeclared else
           ("根级已声明端口 %s" % "、".join(wanted_ports) if wanted_ports
            else "模型没有顶层 Output 元件"))

    # 9) 画布视口必须框住本次生成的电路，否则打开模型看到的是旧内容/空白，
    #    元件其实都在视口外（很容易被误判成「什么都没生成」）。
    viewport = _canvas_viewport(after)
    outside = []

    if viewport is None:
        outside.append("读不到 Schematic 的 Location")
    else:
        left, top, right, bottom = viewport

        for part in design.parts:
            if not (left <= part.x <= right and top <= part.y <= bottom):
                outside.append("%s@(%d,%d)" % (part.name, part.x, part.y))

    record("画布视口", not outside,
           ("视口外：%s" % "、".join(outside[:5])) if outside else
           "视口 [%d, %d; %d, %d] 覆盖全部 %d 个元件"
           % (*viewport, len(design.parts)) if viewport else "")

    failures = [item for item in checks if not item[1]]

    if failures:
        raise TopologyError(
            "生成结果自证失败：\n"
            + "\n".join("  - %s：%s" % (label, detail or "不符")
                        for label, _, detail in failures))

    return checks


def _tail_lines(document) -> list:
    """`Schematic` 块之后的行（例如 DemoSignature）。"""

    lines = document.lines

    for index, line in enumerate(lines):
        if line.strip() == "%s {" % SCHEMATIC_BLOCK:
            stop = _block_end(lines, index, len(lines))

            return lines[stop + 1:]

    return []


def _root_lines(document) -> list:
    """模型设置行：Schematic 之前（不含 Name）+ Schematic 之后。"""

    return _header_lines(document) + _tail_lines(document)


def _format_pairs(key) -> str:
    return " — ".join("%s:%d" % (name, port) for name, port in sorted(key))


def _format_nets(nets) -> str:
    if not nets:
        return "无"

    return "；".join("(%s)" % ", ".join("%s:%d" % terminal
                                        for terminal in sorted(net))
                    for net in nets)


def _port_requirements(add_ground: bool = True,
                       add_measurement: bool = True) -> dict:
    """本次生成要用到的「类型 → 端子号」，交给 mine_templates 找证据。"""

    switches = {"add_ground": bool(add_ground),
                "add_measurement": bool(add_measurement)}
    disabled = {key for key, flag_name in OPTIONAL_KEYS.items()
                if not switches[flag_name]}
    types = {key: component_type
             for key, component_type, *_ in BUCK_LAYOUT}
    ports: dict = {}

    for _, src_key, src_port, dst_key, dst_port, _ in BUCK_LINKS:
        if src_key in disabled or dst_key in disabled:
            continue

        ports.setdefault(types[src_key], set()).add(src_port)
        ports.setdefault(types[dst_key], set()).add(dst_port)

    for key, component_type, *_ in BUCK_LAYOUT:
        if key not in disabled:
            ports.setdefault(component_type, set())

    return ports


def _suggest_origin(document) -> tuple:
    """缺省布局原点：已有内容的下方留一段空隙；空画布用默认左上角。"""

    components = document.components

    if not components:
        return (MARGIN, MARGIN)

    min_x = min(block.position[0] for block in components)
    max_y = max(block.position[1] for block in components)

    return (_snap(min_x, "x"), _snap(max_y + MARGIN * 2, "y"))



# ---------------------------------------------------------------------------
# 对外主接口：生成一张完整的 BUCK 电路
# ---------------------------------------------------------------------------

def build_buck(model_path, output_path, vin, L, C, R_load, fsw=20000.0,
               duty=0.5, *, origin=None, prefix: str = DEFAULT_PREFIX,
               model_name=None, template_models=None, template_roots=None,
               mosfet_ron=0.01, diode_ron=0.01, diode_vf=0.0,
               add_ground: bool = True, add_measurement: bool = True,
               blank_canvas: bool = False,
               overwrite: bool = False) -> BuckBuild:
    """在 model_path 的**副本**里生成一张完整 BUCK 电路，写到 output_path。

    参数
    ----
    model_path        画布模型（只读；元件/连线只加在它的副本里）
    output_path       输出 `.plecs`（不覆盖输入模型；已存在需 overwrite=True）
    vin, L, C, R_load 输入电压(V) / 电感(H) / 电容(F) / 负载(Ω)
    fsw, duty         开关频率(Hz) / 占空比(0~1)，本次为开环固定占空比
    origin            布局左上角（缺省放在已有内容下方，空模型用左上角）
    prefix            元件名前缀（自动生成 BUCK_S1 / BUCK_L1 … 并自动避让重名）
    template_models   额外的模板模型（缺省扫描 TEMPLATE_ROOTS 里的真实模型）
    mosfet_ron / diode_ron / diode_vf  器件非理想参数（默认 0.01Ω / 0V）
    add_ground        是否放接地元件；add_measurement 是否放电压表 + 顶层 Output
    blank_canvas      清空画布内容，只生成新电路（新电路落在左上角，
                      PLECS 打开就能看到；否则新电路排在原有内容下方，要滚动）
                      画布**本来就没有元件**时不必开它——会自动把视口对齐到新电路
                      （results\\TEST\\agent_test1.plecs 就是这种空画布）
    overwrite         输出文件已存在时是否覆盖

    返回 `BuckBuild`（含元件块、连线结果、自证记录）。
    任何一步对不上（模板缺失 / 端子无证据 / 参数名不存在 / 自证不符）都抛
    `TopologyError`，绝不留「看似成功」的错误电路。
    """

    source = Path(model_path)
    target = Path(output_path)

    if target.suffix.lower() != ".plecs":
        raise TopologyError("输出文件必须是 .plecs：%s" % target)

    document = PlecsDocument.load(source)

    if target.resolve() == document.path.resolve():
        raise TopologyError("拒绝覆盖输入模型本身：%s" % target)

    if target.exists() and not overwrite:
        raise TopologyError("输出文件已存在：%s（需显式 overwrite=True）" % target)

    resolved_name = model_name or target.stem
    # 画布原本不含任何元件时，新电路就是画布的全部内容：视口可以整体对齐到它
    # ——效果等同 blank_canvas（打开即见），但不用清空（本来也没内容可清）。
    # 不做这一步时，空画布沿用它自己的 Location，新电路顶部的元件会落在视口
    # 上边界之外（自证第 9 项会如实报"视口外"）。
    fit_view = blank_canvas or not document.components
    library = mine_templates(_port_requirements(add_ground, add_measurement),
                             model_path=document.path,
                             models=template_models, roots=template_roots)
    design = plan_buck(
        vin, L, C, R_load, fsw, duty, library=library,
        existing_names=document.by_name.keys(),
        origin=(origin if origin is not None else
                (MARGIN, MARGIN) if fit_view else _suggest_origin(document)),
        prefix=prefix, mosfet_ron=mosfet_ron, diode_ron=diode_ron,
        diode_vf=diode_vf, add_ground=add_ground,
        add_measurement=add_measurement)
    blocks = [_render_part(library.require(part.component_type), part)
              for part in design.parts]
    names = design.names()
    requests = design.requests(names)
    created = not target.exists()

    # 元件先写进临时目录的副本，再由连线模块写到目标路径：
    # 连线模块拒绝写回自己的输入文件，这样既不覆盖输入模型，也不留中间产物。
    with tempfile.TemporaryDirectory(prefix="plecs_buck_") as tmp:
        staged = Path(tmp) / ("%s_staged.plecs" % target.stem)
        _stage(document, staged, blocks, resolved_name,
               blank_canvas=blank_canvas)

        try:
            wires = connect_components_batch(
                staged, requests, output_path=target,
                model_name=resolved_name, overwrite=overwrite,
                strict_terminals=False,
                # 空白画布没有任何连线：到输入模型 / 扫描过的真实模型里借样板
                wire_fallback_models=[document.path, *library.scanned])

        except PlacementError as exc:
            raise TopologyError("写入连线失败：%s" % exc) from exc

    # 根 Name 写法跟随输入模型（base64 写法 / 纯文本写法），
    # 连线模块与放置模块都只会写 base64，纯文本模型要在最后统一改回来。
    _ensure_plain_name(document.lines, target, resolved_name)

    # 顶层 Output 元件必须配套根级 `Terminal { Type Output }` 声明，
    # 否则 plecs.simulate 会「成功」但返回空波形（详见该函数注释）。
    declared_ports = _declare_output_terminals(target)

    # 新电路排在原有内容下方，视口不对齐到它的话，打开模型看到的是原内容。
    canvas_framed = _frame_canvas(target,
                                  [(part.x, part.y) for part in design.parts],
                                  fit_content=fit_view)

    try:
        checks = _verify_build(document, target, design,
                               blank_canvas=blank_canvas)

    except TopologyError:
        if created and target.exists():
            target.unlink()               # 自证不符：不留半成品

        raise

    notes = list(design.notes)

    if blank_canvas:
        notes.append("已清空画布内容（原 %d 个元件 / %d 条连线），"
                     "模型只含新电路，打开即可见"
                     % (len(document.components), len(document.connections)))

    if declared_ports:
        notes.append("根级声明 Output 端口 %s" % "、".join(declared_ports))

    if canvas_framed and not fit_view:
        notes.append("画布范围已扩到新电路（新电路在 y≈%d 起，打开后向下滚动"
                     "或 View > Zoom to Fit 即可见；PLECS 的打开视图固定在画布"
                     "左上角，文件里改不了）"
                     % min(part.y for part in design.parts))

    if fit_view and not blank_canvas:
        notes.append("画布原本没有元件，视口已对齐到新电路（打开即可见）")

    return BuckBuild(output_path=target, model_name=resolved_name,
                     design=design, components=blocks, wires=wires,
                     checks=checks, notes=notes,
                     library=library)



# ---------------------------------------------------------------------------
# CLI（默认只打印设计；加 --write 才真的生成文件）
# ---------------------------------------------------------------------------

def main(argv: list | None = None) -> int:
    import argparse
    import sys

    parser = argparse.ArgumentParser(
        prog="python -m agent.plecs.topology_builder",
        description="生成开环 BUCK 降压变换器（V5.2）：默认只打印设计，"
                    "加 --write 才写文件")
    parser.add_argument("--model", required=True, help="画布模型路径（只读）")
    parser.add_argument("--output", default=None, help="输出 .plecs 路径")
    parser.add_argument("--vin", type=float, default=24.0, help="输入电压 V")
    parser.add_argument("--L", type=float, default=220e-6, help="电感 H")
    parser.add_argument("--C", type=float, default=470e-6, help="电容 F")
    parser.add_argument("--R", dest="r_load", type=float, default=10.0,
                        help="负载电阻 Ω")
    parser.add_argument("--fsw", type=float, default=20000.0, help="开关频率 Hz")
    parser.add_argument("--duty", type=float, default=0.5, help="占空比 0~1")
    parser.add_argument("--prefix", default=DEFAULT_PREFIX, help="元件名前缀")
    parser.add_argument("--origin", default=None, help="布局左上角 x,y")
    parser.add_argument("--no-ground", action="store_true", help="不放接地元件")
    parser.add_argument("--no-measurement", action="store_true",
                        help="不放电压表 / 顶层输出")
    parser.add_argument("--overwrite", action="store_true", help="允许覆盖输出")
    parser.add_argument("--write", action="store_true", help="真的写入文件")
    parser.add_argument("--templates", action="append", default=None,
                        help="额外的模板模型（可重复）")
    args = parser.parse_args(argv)

    origin = None

    if args.origin:
        pieces = args.origin.replace(";", ",").split(",")

        if len(pieces) != 2:
            print("--origin 需要 x,y 两个数：%r" % args.origin, file=sys.stderr)

            return 2

        origin = (float(pieces[0]), float(pieces[1]))

    try:
        if args.write:
            if not args.output:
                print("--write 需要同时给出 --output", file=sys.stderr)

                return 2

            build = build_buck(
                args.model, args.output, args.vin, args.L, args.C,
                args.r_load, args.fsw, args.duty, origin=origin,
                prefix=args.prefix, template_models=args.templates,
                add_ground=not args.no_ground,
                add_measurement=not args.no_measurement,
                overwrite=args.overwrite)
            print(build.describe())

            return 0 if build.ok() else 1

        document = PlecsDocument.load(args.model)
        library = mine_templates(
            _port_requirements(not args.no_ground, not args.no_measurement),
            model_path=document.path, models=args.templates)
        design = plan_buck(
            args.vin, args.L, args.C, args.r_load, args.fsw, args.duty,
            library=library, existing_names=document.by_name.keys(),
            origin=origin if origin is not None else _suggest_origin(document),
            prefix=args.prefix, add_ground=not args.no_ground,
            add_measurement=not args.no_measurement)
        print(library.describe())
        print()
        print(design.describe())

        return 0

    except PlacementError as exc:
        print("生成失败：%s" % exc, file=sys.stderr)

        return 1


if __name__ == "__main__":
    raise SystemExit(main())
