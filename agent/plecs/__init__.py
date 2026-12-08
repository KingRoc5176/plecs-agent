"""PLECS 侧能力包（V5.0 放置 / V5.1 连线 / V7.5 通用搭建 / V7.8 静态检查 /
V7.9 排版风格）：自动绘制电路的基础模块。

模块分工：
    component_placer.py  只读解析 .plecs + 在**副本**里放置元件（不连线、不仿真）
                         CLI: python -m agent.plecs.component_placer --model <路径> --list
    component_wirer.py   只读解析 .plecs + 在**副本**里写真实 Connection（电气连接）
                         CLI: python -m agent.plecs.component_wirer --model <路径> --nets
    topology_builder.py  专用拓扑生成（开环 BUCK）+ 元件模板证据链（mine_templates）
    circuit_builder.py   通用电路搭建：任意「元件清单 + 连接表」→ 新 .plecs（V7.5）
    lint.py              只读静态检查：R1 幽灵线 / R3 端子重复 / R5 斜线 ...（V7.8）
                         CLI: python -m agent.plecs.lint --model <路径> [--json]
    layout_style.py      只读排版风格度量：宽高比 / 排距 / 抽头堆叠 / 分叉落差（V7.9）
                         CLI: python -m agent.plecs.layout_style --model <路径> [--guide|--positions]
                         （lint 查「会不会坏」，style 查「好不好看」，两个都过才算完）
    gui_session.py       只读识别现成 PLECS 窗口并截图（绝不操作窗口）

约定：所有写操作都只发生在调用方指定的**新文件**上，
不会写回模板模型，也不会调用 PLECS 的 set/save/simulate。
"""

__all__ = [
    # 放置（V5.0）
    "place_component", "place_components", "list_components",
    "component_types", "connection_map", "unique_name", "is_position_free",
    "describe_model", "PlecsDocument", "ComponentBlock", "Placement",
    "PlacementSpec", "PlacementError", "ROTATION_DIRECTIONS",
    "DIRECTION_ROTATIONS", "ROTATIONS",
    # 连线（V5.1）
    "connect_components", "connect_components_batch", "list_connections",
    "electrical_nets", "same_net", "component_terminals", "terminal_info",
    "coordinate_grid", "describe_wiring", "WireSpec", "Wire",
    "TerminalInfo", "ConnectionTemplate", "WireError",
    # 端子取证（V7.10）
    "mine_terminals", "describe_terminals", "TypeTerminals",
    # 符号尺寸（V7.10；实测表 V7.11）
    "library_frames", "frame_for", "oriented_size", "box_rect", "box_gap",
    "describe_sources", "DEFAULT_FRAME", "measured_frames", "frame_source",
    "effective_frames", "MEASURED_PATH",
    # SVG 反解（V7.11）
    "measure_symbols", "collect_boxes", "cluster_boxes", "ProbeError",
    # 通用电路搭建（V7.5）
    "plan_circuit", "build_circuit", "link_from_net",
    "PartSpec", "LinkSpec", "CircuitPlan", "CircuitBuild", "CircuitError",
    # 静态检查（V7.8）
    "lint_model", "lint_document", "describe_rules",
    "LintReport", "LintFinding", "LintError", "Rule", "RULES",
    # 排版风格（V7.9）
    "check_style", "style_guide", "snap",
    "StyleReport", "StyleHint", "STYLE",
    # 原理图 ⇄ 文本网表（V7.12）
    "to_netlist", "parse_netlist", "netlist_to_model", "text_roundtrip",
    "roundtrip", "compare_netlists",
    "Netlist", "NetPart", "NetNode", "NetlistDiff", "NetlistError",
    "NETLIST_VERSION",
]

# 名称 → 所属模块（延迟导入，避免 `python -m` 触发 runpy 的 RuntimeWarning）
_EXPORTS = {}
_EXPORTS.update({name: "component_placer" for name in (
    "place_component", "place_components", "list_components",
    "component_types", "connection_map", "unique_name", "is_position_free",
    "describe_model", "PlecsDocument", "ComponentBlock", "Placement",
    "PlacementSpec", "PlacementError", "ROTATION_DIRECTIONS",
    "DIRECTION_ROTATIONS", "ROTATIONS")})
_EXPORTS.update({name: "component_wirer" for name in (
    "connect_components", "connect_components_batch", "list_connections",
    "electrical_nets", "same_net", "component_terminals", "terminal_info",
    "coordinate_grid", "describe_wiring", "WireSpec", "Wire",
    "TerminalInfo", "ConnectionTemplate", "WireError",
    "mine_terminals", "describe_terminals", "TypeTerminals")})
_EXPORTS.update({name: "circuit_builder" for name in (
    "plan_circuit", "build_circuit", "link_from_net",
    "PartSpec", "LinkSpec", "CircuitPlan", "CircuitBuild", "CircuitError")})
_EXPORTS.update({name: "symbol_size" for name in (
    "library_frames", "frame_for", "oriented_size", "box_rect", "box_gap",
    "describe_sources", "DEFAULT_FRAME", "measured_frames", "frame_source",
    "effective_frames", "MEASURED_PATH")})
_EXPORTS.update({name: "symbol_probe" for name in (
    "measure_symbols", "collect_boxes", "cluster_boxes", "ProbeError")})
_EXPORTS.update({name: "lint" for name in (
    "lint_model", "lint_document", "describe_rules",
    "LintReport", "LintFinding", "LintError", "Rule", "RULES")})
_EXPORTS.update({name: "layout_style" for name in (
    "check_style", "style_guide", "snap", "StyleReport", "StyleHint", "STYLE")})
_EXPORTS.update({name: "netlist" for name in (
    "to_netlist", "parse_netlist", "netlist_to_model", "text_roundtrip",
    "roundtrip", "compare_netlists",
    "Netlist", "NetPart", "NetNode", "NetlistDiff", "NetlistError",
    "NETLIST_VERSION")})


def __getattr__(name):
    """延迟导入：避免 `python -m agent.plecs.<模块>` 触发
    runpy 的 RuntimeWarning（包初始化时已把该模块导入）。"""

    module_name = _EXPORTS.get(name)

    if module_name:
        import importlib

        module = importlib.import_module("." + module_name, __name__)

        return getattr(module, name)

    raise AttributeError("module %r has no attribute %r" % (__name__, name))

