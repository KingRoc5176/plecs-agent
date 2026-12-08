"""V7.7 验证：往返/生成的 Connection 几何与方向保真（Fault -32500 回归）。

背景（实测，2026-11-12）
------------------------
`_rtA/_rtD.plecs` 是 `three_phase_inverter_delta_emi.plecs` 的往返输出
（修复前的现场，已随修复一并删除），电气等价、lint 通过（R1/R5 干净），
但 PLECS 载入报
`Fault -32500: Unconnected terminals overlapped by other elements`。
两个独立成因：

    1. 几何：原始 `Connection` 是**嵌套 Branch 树**，含「纯分叉节点」
       （只有 `Points`、没有 `DstComponent`）。网表只有集合语义，重建时
       被压平成「一条主干 + 平行分支」，PLECS 判成端子重叠；
    2. 方向：`Connection` 是**有向**的（`SrcComponent` 驱动）。重建时端子
       被重新排序，`OUT_VBUS:1 — Vm_dc:3` 变成从顶层 Output 出发，
       另一端成了悬空端子。

修复后 `_rtE.plecs`（保留在 `results/TEST/` 作为样张）载入 + 仿真通过
（`Vm_dc` 800 V，0.005 s，11 点）；同一份往返输出再生成一次只差根级 `Name`，
逐字节相同。

本脚本验证的约定
----------------
    * 全程不碰真实 PLECS：本测试只用 `agent.plecs` 的解析/构建层，
      不 import mcp_server，更不调 load / set / simulate；
    * 模板模型只读：`agent_test1.plecs` 前后逐字节比对；
    * 所有输出写到临时目录，不写 `results/` 下任何文件。

验证目标
--------
    G1 解析：`PlecsDocument.connections` 每条都带 `top_points` 与
       `branch_tree`；纯分叉节点（`to` 为空）被如实保留；
    G2 渲染：`WireSpec.tree` 写回**嵌套** Branch，纯分叉节点只写 `Points`；
       非 5 倍数折点（`sync_buck` 的 `(200, 249)`）在 tree 通道被接受，
       而普通 waypoints 通道仍然拒绝；
    G3 校验：tree 与 branches 互斥、waypoints 与顶层折点必须一致、
       tree 里没有 DstComponent 时无法确定主目标；
    G4 网表：带分支的网记录 `geometry`（root + 顶层折点 + 树），直连的网
       只记 `root`；`with_root_first()` 把原始源端子排到第一位；
       根端子对不上时 `_link_from_node` 退回普通 spec（不带错位几何）；
    G5 端到端：三角逆变器往返后 15 条连接的
       (root, 顶层折点, 树签名) 与原件**逐项相同**，电气等价，源文件未变；
       `sync_buck` 往返后带分支的 4 张网几何逐坐标保真；
    G6 样例卫生：`buck_perf_check.plecs` 及其快照 `_bc_regress.plecs`、
       往返产物 `buck_perf_check_roundtrip.plecs` 的 lint 必须全绿
       （2026-11-13 修掉样例自带的那条 R5 斜线 `BUCK_S1:2 → BUCK_D1:2`：
       `(460,300) → (300,700)` 改成 `[460, 700; 300, 700]` 先竖后横），
       且快照仍是源模型只改 root `Name` 的逐字符副本。

    G6 盯的是「样张别退化」。人工排查别的模型用常驻工具
    `results\\TEST\\inspect_geometry.py`
    （`connections` / `diff` / `signature` / `terminals` / `positions` / `splice`）。

运行
----
    # 脚本式（分节打印，失败项列在末尾）
    cd D:\\PLECS_AGENT
    $env:PYTHONIOENCODING='utf-8'
    & 'D:\\Python\\python.exe' test\\v77_roundtrip_geometry_test.py

    # pytest 式（6 个用例，每个 case 一节）
    # 实测 pytest 9.2.0：6 passed（2026-11-13）；未装时先
    #   & 'D:\\Python\\python.exe' -m pip install pytest
    & 'D:\\Python\\python.exe' -m pytest test\\v77_roundtrip_geometry_test.py -q

两种入口共用同一批 `case_g1..case_g6`：脚本入口按 `CASES` 顺序打印分节标题，
pytest 入口用 `_run_case()` 把 `check()` 记下的失败项转成断言。
`pytest test` 现在可以整套跑（实测 19 passed）：同目录 `v70~v76` 等旧脚本是
模块级自上而下执行的（import 阶段就开跑，其中若干会真的连 PLECS），
已由 `test/conftest.py` 的 `collect_ignore` 排除。
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from agent.plecs import circuit_builder, component_wirer, lint, netlist  # noqa: E402
from agent.plecs.component_placer import PlecsDocument  # noqa: E402

PASSED = []
FAILED = []
TMP_ROOT = tempfile.mkdtemp(prefix="v77_roundtrip_")

INVERTER_FILE = os.path.join(ROOT_DIR, "results", "TEST",
                             "three_phase_inverter_delta_emi.plecs")
SYNC_BUCK_FILE = os.path.join(ROOT_DIR, "results", "TEST", "sync_buck.plecs")
BLANK_CANVAS_FILE = os.path.join(ROOT_DIR, "results", "TEST", "agent_test1.plecs")
BUCK_SAMPLE_FILE = os.path.join(ROOT_DIR, "results", "TEST",
                                "buck_perf_check.plecs")
BUCK_SNAPSHOT_FILE = os.path.join(ROOT_DIR, "results", "TEST",
                                  "_bc_regress.plecs")
BUCK_ROUNDTRIP_FILE = os.path.join(ROOT_DIR, "results", "TEST",
                                   "buck_perf_check_roundtrip.plecs")


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASSED.append(name)
        print("  [通过] %s" % name)

    else:
        FAILED.append(name)
        print("  [失败] %s %s" % (name, detail))


def section(title: str) -> None:
    print("\n" + "=" * 60)
    print(title)
    print("=" * 60)


def raises(call, error=Exception):
    """执行 call，返回异常实例；没抛就返回 None。"""

    try:
        call()

    except error as exc:
        return exc

    return None


def tree_signature(nodes) -> tuple:
    """`branch_tree`（解析层的 dict 形式）→ 可比较的签名。"""

    return tuple((tuple(tuple(point) for point in node["points"]),
                  node["to"], node["to_terminal"],
                  tree_signature(node["children"]))
                 for node in nodes)


def connection_signature(path) -> list:
    """每条 Connection 的 (源端子, 顶层折点, 树签名, 展开后的目标路径)。"""

    document = PlecsDocument.load(path)
    return [(connection["src"], connection["src_terminal"],
             tuple(tuple(point) for point in connection["top_points"]),
             tree_signature(connection["branch_tree"]),
             tuple((link["to"], link["to_terminal"],
                    tuple(tuple(point) for point in link["points"]))
                   for link in connection["links"]))
            for connection in document.connections]


def has_fork_node(nodes) -> bool:
    """树里是否存在纯分叉节点（有 `Points` 但没有 `DstComponent`）。"""

    for node in nodes:
        if not node["to"]:
            return True

        if has_fork_node(node["children"]):
            return True

    return False


def tree_depth(nodes) -> int:
    return max([1 + tree_depth(node["children"]) for node in nodes] or [0])


def count_nodes(nodes) -> int:
    return sum(1 + count_nodes(node["children"]) for node in nodes)


def branches_of(lines) -> list:
    """返回渲染结果里 `Branch {` 的缩进层级序列（不含 `Connection {` 本身）。"""

    return [len(line) - len(line.lstrip(" "))
            for line in lines if line.strip() == "Branch {"]


def sample_tree():
    """G2 用的样例树：(`顶层折点`, `节点序列`)，含 2 层纯分叉节点。

    形状对齐 `V_dc1:1` 的真实结构（顶层两点 → 分叉 → 再分叉 → 4 个目标）。
    """

    tree = ((250, 100), (1500, 100))
    nodes = ((((400, 100),), "", None,
              ((((700, 100),), "", None,
                ((((1100, 100),), "Q3", 1, ()), ((), "Q1", 1, ()))),
               ((), "Vm_dc", 1, ()))),
             ((), "Q5", 1, ()))
    return tree, nodes


def case_g1() -> None:
    """解析层：`Connection` 带顶层折点 + 完整 `Branch` 树。"""

    inverter = PlecsDocument.load(INVERTER_FILE)
    check("三角逆变器 15 条 Connection 都解析出 top_points/branch_tree",
          len(inverter.connections) == 15
          and all("top_points" in item and "branch_tree" in item
                  for item in inverter.connections),
          "实际 %d 条" % len(inverter.connections))

    first = inverter.connections[0]
    check("V_dc1:1 顶层折点原样保留 [(250,100),(1500,100)]",
          [tuple(point) for point in first["top_points"]]
          == [(250, 100), (1500, 100)],
          repr(first["top_points"]))
    check("V_dc1:1 的 Branch 树 3 层 / 6 个节点",
          tree_depth(first["branch_tree"]) == 3
          and count_nodes(first["branch_tree"]) == 6,
          "深度 %d / 节点 %d" % (tree_depth(first["branch_tree"]),
                                 count_nodes(first["branch_tree"])))
    check("V_dc1:1 树里含 2 个纯分叉节点（只有 Points、无 DstComponent）",
          sum(1 for node in [first["branch_tree"][0],
                             first["branch_tree"][0]["children"][0]]
              if not node["to"]) == 2)
    check("Q1:2 这类「无分叉但嵌套」的树也被保留（2 个节点）",
          count_nodes(inverter.connections[2]["branch_tree"]) == 2,
          repr(inverter.connections[2]["branch_tree"]))

    sync_buck = PlecsDocument.load(SYNC_BUCK_FILE)
    non_grid = [connection["top_points"] for connection in sync_buck.connections
                if any(point[0] % 5 or point[1] % 5
                       for point in connection["top_points"])]
    check("sync_buck 存在非 5 倍数折点 (200, 249)（tree 通道必须原样接受）",
          [(200, 249)] in non_grid, repr(non_grid[:6]))


def case_g2() -> None:
    """渲染层：写回**嵌套** Branch，纯分叉节点只写 `Points`。"""

    inverter = PlecsDocument.load(INVERTER_FILE)
    first = inverter.connections[0]
    template = component_wirer.connection_template(inverter, "Wire")
    tree, nodes = sample_tree()
    spec = component_wirer.WireSpec(component_a="V_dc1", port_a=1,
                                    component_b="", port_b=None,
                                    tree=(tree, nodes))
    spec.validate()

    check("tree 模式自动把第一个 DstComponent 定为主目标",
          (spec.component_b, spec.port_b) == ("Q3", 1),
          "%r / %r" % (spec.component_b, spec.port_b))
    check("tree 模式把顶层折点接管为 waypoints", spec.waypoints == tree,
          repr(spec.waypoints))

    lines = component_wirer.render_connection(spec, template)
    indents = branches_of(lines)
    check("渲染出 6 个 Branch 且缩进按层递增（3 个层级）",
          len(indents) == 6 and indents == [6, 8, 10, 10, 8, 6]
          and len(set(indents)) == 3, repr(indents))

    body = "\n".join(lines)
    check("只有带 DstComponent 的节点写元件（纯分叉节点只写 Points）",
          body.count("DstComponent") == 4, "DstComponent 出现 %d 次"
          % body.count("DstComponent"))
    check("没有出现平铺的 DstComponent 顶层字段（与 Branch 互斥）",
          all(line.strip().startswith(("Connection", "Branch", "Type",
                                       "SrcComponent", "SrcTerminal",
                                       "Points", "DstComponent",
                                       "DstTerminal", "}"))
              for line in lines))
    check("渲染出的 Branch 数等于原始树的节点数（5）",
          body.count("Branch {") == count_nodes(first["branch_tree"]),
          "重建 %d / 原始节点 %d"
          % (body.count("Branch {"), count_nodes(first["branch_tree"])))

    off_grid = component_wirer.WireSpec(component_a="V1", port_a=2,
                                        component_b="", port_b=None,
                                        tree=(((200, 249),),
                                              (((), "GND", 1, ()),)))
    check("非 5 倍数折点在 tree 通道被接受（(200, 249)）",
          raises(off_grid.validate) is None)

    plain = component_wirer.WireSpec(component_a="V1", port_a=2,
                                     component_b="GND", port_b=1,
                                     waypoints=((200, 249),))
    error = raises(plain.validate)
    check("普通 waypoints 通道对同一折点仍然报错（网格约束没被放松）",
          isinstance(error, component_wirer.WireError), repr(error))


def case_g3() -> None:
    """校验层：tree 与 branches 互斥、折点必须一致、主目标可判定。"""

    tree, nodes = sample_tree()
    both = component_wirer.WireSpec(component_a="V_dc1", port_a=1,
                                    component_b="Q3", port_b=1,
                                    tree=(tree, nodes),
                                    branches=(("Q5", 1, ()),))
    check("tree 与 branches 同时给 → 报错",
          isinstance(raises(both.validate), component_wirer.WireError))

    mismatched = component_wirer.WireSpec(component_a="V_dc1", port_a=1,
                                          component_b="Q3", port_b=1,
                                          waypoints=((250, 100),),
                                          tree=(tree, nodes))
    check("waypoints 与 tree 顶层折点不一致 → 报错",
          isinstance(raises(mismatched.validate), component_wirer.WireError))

    no_target = component_wirer.WireSpec(
        component_a="V_dc1", port_a=1, component_b="", port_b=None,
        tree=(tree, (((400, 100), "", None, ()),)))
    check("树里没有 DstComponent 且未给主目标 → 报错",
          isinstance(raises(no_target.validate), component_wirer.WireError))

    check("tree 节点有元件名却没端子号 → 报错",
          isinstance(raises(lambda: component_wirer.WireSpec(
              component_a="V_dc1", port_a=1, component_b="", port_b=None,
              tree=(tree, (((), "Q3", None, ()),))).validate()),
              component_wirer.WireError))


def case_g4() -> None:
    """网表层：几何索引 + 根端子方向。"""

    netlist_inverter = netlist.to_netlist(INVERTER_FILE)
    with_geometry = [node for node in netlist_inverter.nets if node.geometry]
    check("带分支的 8 张网记录了 geometry（root + 顶层折点 + 树）",
          len(with_geometry) == 8, "实际 %d 张" % len(with_geometry))
    check("直连网不记 geometry（折点交给常规路由），但仍记 root",
          all(not node.geometry and node.root
              for node in netlist_inverter.nets if not node.geometry),
          "无 geometry 的网 %d 张，缺 root 的 %d 张"
          % (len([node for node in netlist_inverter.nets if not node.geometry]),
             len([node for node in netlist_inverter.nets
                  if not node.geometry and not node.root])))

    vbus = [node for node in netlist_inverter.nets
            if set(node.terminals) == {("Vm_dc", 3), ("OUT_VBUS", 1)}]
    check("OUT_VBUS:1 — Vm_dc:3 这张网被识别为信号网", len(vbus) == 1,
          repr([node.terminals for node in netlist_inverter.nets][:3]))
    check("原始根端子 Vm_dc:3 被排到 terminals[0]（方向不被重排）",
          bool(vbus) and vbus[0].terminals[0] == ("Vm_dc", 3)
          and vbus[0].root == ("Vm_dc", 3),
          repr(vbus[0].terminals[:2] if vbus else None))
    check("已排好序的网再调 with_root_first 是幂等的",
          bool(vbus) and vbus[0].with_root_first().terminals
          == vbus[0].terminals)

    # 人为把端子顺序倒过来：几何带的根对不上，必须退回普通 spec（不带错位几何）
    flipped_spec = None

    for node in netlist_inverter.nets:
        if node.geometry:
            flipped = netlist.NetNode(terminals=tuple(reversed(node.terminals)),
                                      wire_type=node.wire_type,
                                      geometry=node.geometry, root=node.root)
            flipped_spec = netlist._link_from_node(1, flipped)
            break

    check("根端子对不上时 _link_from_node 不带错位几何（退回普通 spec）",
          flipped_spec is not None and not flipped_spec.tree,
          repr(getattr(flipped_spec, "tree", None)))


def case_g5() -> None:
    """端到端：往返后连接几何与方向逐项保真。"""

    sync_buck = PlecsDocument.load(SYNC_BUCK_FILE)
    source_before = Path(INVERTER_FILE).read_bytes()
    _left, _right, diff, target, build = netlist.roundtrip(
        INVERTER_FILE, template_model=BLANK_CANVAS_FILE,
        output_file=os.path.join(TMP_ROOT, "inverter_rt.plecs"),
        overwrite=True)
    check("三角逆变器往返：电气语义等价", diff.same_electrical,
          diff.describe()[:400])
    check("三角逆变器往返：元件几何无损（坐标/朝向/翻转都没漂移）",
          not diff.known_losses(), "；".join(diff.known_losses()))
    check("三角逆变器往返：构建自证通过",
          not build.failures(), str(build.failures())[:300])

    before = connection_signature(INVERTER_FILE)
    after = connection_signature(target)
    check("15 条 Connection 的 (root, 顶层折点, 树, 展开路径) 逐项相同",
          len(before) == len(after)
          and set(map(repr, before)) == set(map(repr, after)),
          "原始独有 %d / 重建独有 %d"
          % (len(set(map(repr, before)) - set(map(repr, after))),
             len(set(map(repr, after)) - set(map(repr, before)))))
    check("往返输出里 8 条带树连接仍有纯分叉节点",
          sum(1 for connection in PlecsDocument.load(target).connections
              if has_fork_node(connection["branch_tree"])) >= 2,
          "含分叉节点的连接 %d 条"
          % sum(1 for connection in PlecsDocument.load(target).connections
                if has_fork_node(connection["branch_tree"])))
    check("源模型未被覆盖（逐字节比对）",
          Path(INVERTER_FILE).read_bytes() == source_before)

    _sl, _sr, sync_diff, sync_target, _sb = netlist.roundtrip(
        SYNC_BUCK_FILE, template_model=BLANK_CANVAS_FILE,
        output_file=os.path.join(TMP_ROOT, "sync_buck_rt.plecs"),
        overwrite=True)
    check("sync_buck 往返：电气语义等价", sync_diff.same_electrical,
          sync_diff.describe()[:400])

    branched_before = {repr(tree_signature(connection["branch_tree"]))
                       for connection in sync_buck.connections
                       if connection["branch_tree"]}
    branched_after = {repr(tree_signature(connection["branch_tree"]))
                      for connection in PlecsDocument.load(sync_target).connections
                      if connection["branch_tree"]}
    check("sync_buck 的 4 棵 Branch 树逐坐标保真（含非网格折点 (200,249)）",
          branched_before and branched_before == branched_after,
          "丢失 %d 棵" % len(branched_before - branched_after))


def case_g6() -> None:
    """G6：样例模型走线卫生 —— buck 样例与它的快照/往返产物都不许有 lint error。

    2026-11-13 修的是样例自己带来的一条斜线：`BUCK_S1:2 → BUCK_D1:2` 的
    `(460, 300) → (300, 700)`（R5/error，PLECS 里走线斜穿）。修法是给它插一个
    正交折点 `[460, 700; 300, 700]`，并把快照 `_bc_regress.plecs`（历史上就是
    源模型的改名副本）和往返产物一起重新生成。

    这条用例盯住三件事：
        1. 三个文件都 lint 干净（error / warning 都是 0）；
        2. 快照必须仍然是「源模型只改 root Name」的逐字符副本；
        3. 往返产物里那条线的折点顺序确实是先竖后横（不接受回退成斜线）。
    """

    for label, path in (("样例源模型", BUCK_SAMPLE_FILE),
                        ("回归快照", BUCK_SNAPSHOT_FILE),
                        ("往返产物", BUCK_ROUNDTRIP_FILE)):
        if not os.path.isfile(path):
            check("%s 存在（%s）" % (label, os.path.basename(path)), False, path)
            continue

        report = lint.lint_model(path)
        counts = report.counts
        check("%s lint 全绿（%s）" % (label, os.path.basename(path)),
              counts["error"] == 0 and counts["warning"] == 0,
              report.describe()[:400])

    sample = Path(BUCK_SAMPLE_FILE).read_text(encoding="utf-8")
    snapshot = Path(BUCK_SNAPSHOT_FILE).read_text(encoding="utf-8")
    check("回归快照只是源模型的改名副本",
          snapshot == sample.replace('  Name          "buck_out"',
                                     '  Name          "_bc_regress"', 1))

    document = PlecsDocument.load(BUCK_ROUNDTRIP_FILE)
    routed = [(link["to"], link["to_terminal"], list(link["points"]))
              for connection in document.connections
              for link in connection["links"]
              if connection["src"] == "BUCK_S1"
              and link["to"] == "BUCK_D1"]
    check("往返产物里 BUCK_S1:2 → BUCK_D1:2 是先竖后横的正交折线",
          routed and routed[0][2] == [(460, 300), (460, 700), (300, 700)],
          repr(routed))


CASES = (
    ("G1 解析层：Connection 带顶层折点 + 完整 Branch 树", case_g1),
    ("G2 渲染层：嵌套 Branch + 非网格折点", case_g2),
    ("G3 校验层：tree 与 branches 互斥、折点必须一致、主目标可判定", case_g3),
    ("G4 网表层：几何索引 + 根端子方向", case_g4),
    ("G5 端到端：往返后连接几何与方向逐项保真", case_g5),
    ("G6 样例模型：走线卫生（lint 全绿）+ 快照同步", case_g6),
)


def main() -> int:
    """依次跑完 CASES，打印分节标题与逐项结果；返回进程退出码。"""

    print("TMP_ROOT = %s" % TMP_ROOT)

    for title, callback in CASES:
        section(title)
        callback()

    print("\n" + "=" * 60)
    print("通过 %d 项 / 失败 %d 项" % (len(PASSED), len(FAILED)))

    for name in FAILED:
        print("  [未通过] %s" % name)

    print("输出目录：%s" % TMP_ROOT)
    print("=" * 60)
    return 0 if not FAILED else 1


def _run_case(callback) -> None:
    """pytest 入口：单跑一个 case，把 `check()` 的失败转成断言。

    `check()` 是「记录不抛异常」的脚本式判定，本节内失败项会落在 `FAILED`
    里；这里在跑前清空、跑后取快照，再一并断言，保证 pytest 能看见红色。
    """

    del PASSED[:]
    del FAILED[:]

    try:
        callback()

    finally:
        failures = list(FAILED)
        del PASSED[:]
        del FAILED[:]

    assert not failures, "失败 %d 项：%s" % (len(failures), failures)


def test_g1_parse_connection_geometry() -> None:
    _run_case(case_g1)


def test_g2_render_nested_branches() -> None:
    _run_case(case_g2)


def test_g3_validation_rules() -> None:
    _run_case(case_g3)


def test_g4_netlist_geometry_and_root() -> None:
    _run_case(case_g4)


def test_g5_roundtrip_end_to_end() -> None:
    _run_case(case_g5)


def test_g6_sample_models_clean() -> None:
    _run_case(case_g6)


if __name__ == "__main__":   # pragma: no cover
    raise SystemExit(main())


