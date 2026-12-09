"""正交布线（V7.12）：把「一条电气网上的若干端子」算成 PLECS 合法的折点。

为什么单独成模块
----------------
这套算法原先长在 `topology_builder.py` 里，只服务开环 BUCK 一个拓扑。
结果是：`build_topology` 产出的电路走线干净、`plecs_lint_schematic` 零 error、
能直接仿真；而走 `circuit_builder.link_from_net` 的通用搭建（含
`netlist.netlist_to_model` 的结构层重建）**完全不算折点**——多分支网写成
「顶层无 `Points` + 若干无折点 `Branch`」，lint 报 R1，PLECS 画幽灵线，
载入后仿真直接被拒：

    Fault -32500: Unconnected terminals overlapped by other elements

同一个项目里两套走线质量，根因就是这段算法只被一个调用方看得见。所以把它
提到独立模块，`topology_builder` 与 `circuit_builder` 共用同一份实现。

三条实测约束（全部从真实模型反推，不是猜的）
--------------------------------------------
1. **正交**：折点必须与元件中心共线，即 `dx == 0` 或 `dy == 0`。
   证据：`BUCK.plecs` 里 116 个折点相对所属元件中心的偏移**清一色**共线；
   斜向悬空折点会让 PLECS 无法正交接入端子，载入报
   `Cannot create connection`。

2. **不压符号**：折点必须落在**所有**元件符号（含端子引线）之外，连线的
   两端元件也不例外。证据（V7.1 端到端）：折点距元件中心仅 60 格时，
   PLECS 报 `Cannot create connection to terminal N of <元件>`，7 个失败
   端子全部是折点压在符号或端子引线上的连接。

3. **主干唯一**：一条网只写一个 `Connection`，其余端子降为 `Branch`。
   证据：PLECS 里同一个端子不允许被两条 Connection 引用（V7.1 实测 7 个
   端子报错，与 7 条重复引用一一对应）。

对外接口
--------
    route_points(positions, directions, src, dst)  单条连线的折点（L 形）
    relative_points(trunk, route)                  主干前缀 → 分支相对折点
    route_net(positions, directions, terminals)    一条网 → (主干, 分支折点)

`positions` / `directions` 都是 `{元件名: 值}`，来源是 `ComponentBlock.position`
与 `ComponentBlock.direction`；库解析不到朝向时按 `right` 处理（与
`component_placer` 的缺省一致）。
"""

from __future__ import annotations

import math

from .component_placer import PlacementError
from .symbol_size import box_rect

__all__ = [
    "GRID", "BOX_HALF_VERTICAL", "BOX_HALF_HORIZONTAL", "RoutingError",
    "snap_coordinate", "symbol_half_size", "outside_symbols", "route_points",
    "route_from", "relative_points", "route_net", "route_avoiding",
    "obstacle_rects", "path_blocked", "describe_geometry",
]


class RoutingError(PlacementError):
    """布线失败：坐标重合 / 折点无法落在任何元件之外。"""


# PLECS 原理图坐标网格（实测：所有真实模型的元件 Position 都是 5 的倍数）
GRID = 5

# 元件符号（含端子引线）的包围盒半尺寸，按放置朝向区分。
# 数据来源：`BUCK.plecs` 实测端子偏移 —— DCVoltageSource(down) 是
# (0,-110)/(0,+100)、Capacitor(down) 是 (0,-70)/(0,+50)、
# Inductor(left) 是 (-30,0)/(+35,0)，故竖直元件半高约 110、水平元件半宽约 40，
# 这里各留余量。
BOX_HALF_VERTICAL = (50, 130)       # 竖直放置（up/down）：(半宽, 半高)
BOX_HALF_HORIZONTAL = (130, 50)     # 水平放置（left/right）：(半宽, 半高)

# 端子偏移表：(Type, Direction, Flipped) -> {terminal: (dx, dy)}，相对元件中心。
# 与 server/check_connection_geometry.py 同源（BUCK / sync_buck 实测校准）。
#
# 为什么路由不再用「元件中心」：真实端子距中心只有 ±20 左右，之前用中心当
# 端点算折点，折点与端子错位，PLECS 会用真实端子再补一段线，于是出现大跨度
# 飞线和斜穿元件（V8.4 修复）。
TERMINAL_OFFSETS = {
    ("DCVoltageSource", "up", "off"): {1: (0, -84), 2: (0, 4)},
    # BUCK 官方样例：Direction down + Flipped on，1（+）在顶部。
    # flipped off 是镜像，1 会落到下方——母线正极在上时必须用 on。
    ("DCVoltageSource", "down", "on"): {1: (0, -110), 2: (0, 100)},
    ("DCVoltageSource", "down", "off"): {1: (0, 100), 2: (0, -110)},
    ("MosfetWithDiode", "up", "off"): {1: (0, -19), 2: (0, 21), 3: (-29, 0)},
    ("MosfetWithDiode", "down", "off"): {1: (0, 19), 2: (0, -21), 3: (-29, 0)},
    ("MosfetWithDiode", "right", "off"): {1: (-19, 0), 2: (21, 0), 3: (0, -29)},
    ("MosfetWithDiode", "left", "off"): {1: (19, 0), 2: (-21, 0), 3: (0, -29)},
    # 注意左右是镜像的：BUCK.plecs 实测 direction=left 时 1 在左、2 在右。
    ("Inductor", "right", "off"): {1: (27, 0), 2: (-27, 0)},
    ("Inductor", "left", "off"): {1: (-27, 0), 2: (27, 0)},
    ("Inductor", "up", "off"): {1: (0, -27), 2: (0, 27)},
    ("Inductor", "down", "off"): {1: (0, 27), 2: (0, -27)},
    ("Capacitor", "down", "on"): {1: (0, -24), 2: (0, 11)},
    ("Capacitor", "down", "off"): {1: (0, -24), 2: (0, 11)},
    ("Capacitor", "up", "on"): {1: (0, 24), 2: (0, -11)},
    ("Capacitor", "up", "off"): {1: (0, 24), 2: (0, -11)},
    ("Resistor", "down", "on"): {1: (0, -19), 2: (0, 16)},
    ("Resistor", "down", "off"): {1: (0, -19), 2: (0, 16)},
    ("Resistor", "right", "off"): {1: (20, 0), 2: (-20, 0)},
    ("Resistor", "left", "off"): {1: (-20, 0), 2: (20, 0)},
    # 电压表 up（BUCK 实测）：1 在上、2 在下、3（信号）在右。
    ("Voltmeter", "up", "off"): {1: (0, -60), 2: (0, 60), 3: (40, 0)},
    ("Voltmeter", "down", "on"): {1: (0, 60), 2: (0, -60), 3: (-40, 0)},
    ("Ground", "right", "off"): {1: (0, 0)},
    ("Ground", "up", "off"): {1: (0, 0)},
    ("Ground", "down", "off"): {1: (0, 0)},
    ("Output", "right", "off"): {1: (-10, 0)},
}


def terminal_xy(name, port, positions, directions, kinds=None):
    """元件端子绝对坐标；查不到类型/方向/端子时退回元件中心（旧行为）。"""

    position = positions.get(name)

    if position is None:
        return None

    kind = (kinds or {}).get(name)
    direction = (directions.get(name) or "right").lower()

    offsets = None

    if kind:
        offsets = TERMINAL_OFFSETS.get((kind, direction, "off"))

        if offsets is None:
            offsets = TERMINAL_OFFSETS.get((kind, direction, "on"))

    if not offsets or port not in offsets:
        return tuple(position)

    dx, dy = offsets[port]

    return (position[0] + dx, position[1] + dy)

# 坐标绝对值上限：超出说明调用方传了脏数据（真实画布不会这么大）
_COORDINATE_LIMIT = 100000


def snap_coordinate(value, label: str = "坐标", *,
                    grid: int = GRID, error=RoutingError) -> int:
    """把坐标对齐到模型网格（非网格坐标会让 PLECS 显示错位）。"""

    try:
        number = float(value)
    except (TypeError, ValueError):
        raise error("%s 不是数值：%r" % (label, value))

    if not math.isfinite(number):
        raise error("%s 必须是有限数值：%r" % (label, value))

    if abs(number) > _COORDINATE_LIMIT:
        raise error("%s 超出合理坐标范围：%r" % (label, value))

    return int(round(number / grid) * grid)


def symbol_half_size(direction) -> tuple:
    """按朝向取符号（含端子引线）的半尺寸 `(半宽, 半高)`。"""

    if (direction or "").lower() in ("up", "down"):
        return BOX_HALF_VERTICAL

    return BOX_HALF_HORIZONTAL


def outside_symbols(point, positions, directions) -> bool:
    """折点是否落在**所有**元件符号（含端子引线）之外。

    注意这里**不排除**连线两端的元件：折点压在端点元件的符号或端子上，
    PLECS 就会报 `Cannot create connection to terminal N`。
    """

    x, y = point

    for key, (px, py) in positions.items():
        half_w, half_h = symbol_half_size(directions.get(key))

        if abs(x - px) <= half_w and abs(y - py) <= half_h:
            return False

    return True


def _clearance(point, positions) -> float:
    """折点到最近元件中心的切比雪夫距离（越大越空旷）。"""

    if not positions:
        return float("inf")

    return min(max(abs(point[0] - px), abs(point[1] - py))
               for px, py in positions.values())


def route_points(positions, directions, src_key: str, dst_key: str, *,
                 error=RoutingError) -> tuple:
    """给一条连线挑折点，同时满足正交与不压符号两个约束。

    返回 `((x, y), ...)`：L 形的直角顶点。对 src 共 x、对 dst 共 y（或反之），
    这样从源端子出来先竖直再水平，整条线只有正交段。

    同一行 / 同一列时取中点（一条直线，不需要拐弯）；坐标重合则报错。
    """

    if src_key not in positions:
        raise error("布线找不到元件 %r 的坐标" % (src_key,))

    if dst_key not in positions:
        raise error("布线找不到元件 %r 的坐标" % (dst_key,))

    ax, ay = positions[src_key]
    bx, by = positions[dst_key]

    if (ax, ay) == (bx, by):
        raise error("元件坐标重合：%s 与 %s 都在 (%d, %d)，无法布线"
                    % (src_key, dst_key, ax, ay))

    if ay == by:                                    # 同一行 → 水平线取中点
        candidates = [((ax + bx) // 2, ay)]

    elif ax == bx:                                  # 同一列 → 垂直线取中点
        candidates = [(ax, (ay + by) // 2)]

    else:                                           # 错开 → L 形两种走法
        candidates = [(ax, by), (bx, ay)]

    # 不做网格吸附：L 形拐点必须与端子严格共线。真实端子常落在 y=41 这种
    # 非 5 倍坐标上，吸附到 40 会把最后一段变成 1 格斜线（V8.4 飞线根因）。
    snapped = [(int(round(x)), int(round(y))) for x, y in candidates]

    for point in snapped:
        if outside_symbols(point, positions, directions):
            return (point,)

    # 都压到符号上：退而求其次，取「离最近元件最远」的那个，保证至少正交。
    return (max(snapped, key=lambda point: _clearance(point, positions)),)


def route_from(point, positions, directions, dst_key: str, *,
               error=RoutingError) -> tuple:
    """从**任意点**出发到 `dst_key` 元件的正交折线（绝对坐标，不含起点）。

    这是分支接入的正确算法，也是 `relative_points` 的替代品：PLECS 的
    `Branch.Points` 是**从父级终点继续走**，所以每一枝只该写自己的那一段。

    为什么不能沿用「从根出发的完整路径再剥主干前缀」（`relative_points` 的
    做法）：不同目标的 L 形走法本来就不同，前缀未必重合。实测反例——`Cf_ab`
    在 (2420,725)、主目标 `Cf_ca` 在 (?,965) 时主干取 `(2420,965)`，而到
    `R_ab`(2570,725) 的同行走法是中点 `(2495,725)`，剥前缀得到完整路径
    `[(2495,725)]`，拼在主干后面就是 `(2420,965) → (2495,725)` 的**斜线**
    （lint R5，7 条 error）。

    返回空元组表示这一段不需要折点（与目标同行或同列，一条直线就到）。
    """

    if dst_key not in positions:
        raise error("布线找不到元件 %r 的坐标" % (dst_key,))

    px, py = point
    dx, dy = positions[dst_key]

    if (px, py) == (dx, dy):        # 起点就是目标：无需走线
        return ()

    if px == dx or py == dy:        # 同列 / 同行：一段直线，不需要拐弯
        return ()

    candidates = [(px, dy), (dx, py)]     # 两种 L 形（先竖后横 / 先横后竖）

    # 同样不做网格吸附：拐点必须与端子共线。
    snapped = [(int(round(x)), int(round(y))) for x, y in candidates]

    # 起点本身常在元件符号里（主干终点通常贴着元件），所以只校验拐点。
    for candidate in snapped:
        if outside_symbols(candidate, positions, directions):
            return (candidate,)

    return (max(snapped, key=lambda item: _clearance(item, positions)),)


# 端子引线余量：`symbol_frames.json` 给的是**符号外框**（Capacitor 只有 24×16），
# 而端子引线还会再外伸一段（`BUCK.plecs` 实测 Capacitor(down) 的端子偏移是
# (0,-70)/(0,+50)）。走线压到引线上同样会被 PLECS 判成
# `Unconnected terminals overlapped by other elements`，所以避障矩形要外扩。
# V8.4：从 80 收到 30。端子实测距中心只有 ±20~24，80 会把每个元件外扩成
# 200 宽的禁区，逼着路由器绕大 U 形（用户反馈的「飞线」主因之一）。
LEAD_MARGIN = 30

# 绕行时试探的偏移量（模型单位，均为 5 的倍数，便于对齐网格）。
# 档位要覆盖到「绕过整片电路」的量级：三相逆变器里 GND 到最左上角的
# V_dc1 要横跨约 1000 个模型单位，只给到 320 时路由器找不到干净路径，
# 会退回「冲突最少」的兜底、把线从电路中部横穿过去（实测）。
DETOUR_STEPS = (60, 100, 140, 180, 240, 320, 420, 540, 700, 900, 1150)


def obstacle_entries(positions: dict, directions: dict, kinds: dict,
                     skip=()) -> list:
    """每个元件的避障矩形，带元件名：`[(name, (x1, y1, x2, y2)), ...]`。"""

    entries = []

    for name, position in positions.items():
        if name in skip:
            continue

        kind = kinds.get(name)

        if not kind:
            continue

        try:
            x1, y1, x2, y2 = box_rect(position, kind,
                                      directions.get(name, "right"))
        except Exception:      # 尺寸表异常时退回保守方框，绝不因此中断布线
            half_w, half_h = symbol_half_size(directions.get(name))
            x1, y1 = position[0] - half_w, position[1] - half_h
            x2, y2 = position[0] + half_w, position[1] + half_h

        entries.append((name, (x1 - LEAD_MARGIN, y1 - LEAD_MARGIN,
                               x2 + LEAD_MARGIN, y2 + LEAD_MARGIN)))

    return entries


def obstacle_rects(positions: dict, directions: dict, kinds: dict,
                   skip=()) -> list:
    """每个元件的避障矩形 `(x1, y1, x2, y2)`（符号外框 + 端子引线余量）。"""

    return [rect for _name, rect in
            obstacle_entries(positions, directions, kinds, skip)]


def _segment_hits(rect, p1, p2) -> bool:
    """轴对齐线段是否与矩形相交（贴边也算冲突，宁可绕远）。"""

    x1, y1, x2, y2 = rect
    ax, ay = p1
    bx, by = p2

    if ay == by:                                    # 水平段
        if not (y1 <= ay <= y2):
            return False

        lo, hi = (ax, bx) if ax <= bx else (bx, ax)
        return lo <= x2 and hi >= x1

    if ax == bx:                                    # 竖直段
        if not (x1 <= ax <= x2):
            return False

        lo, hi = (ay, by) if ay <= by else (by, ay)
        return lo <= y2 and hi >= y1

    return True         # 斜线段一律算冲突：调用方不该产出斜段


def _point_near_segment(point, segment, radius: float = 14.0) -> bool:
    """点到轴对齐线段的距离是否在 `radius` 内（用来放行本网端子附近）。"""

    px, py = point
    (ax, ay), (bx, by) = segment

    if ax == bx:
        lo, hi = sorted((ay, by))
        return abs(px - ax) <= radius and lo - radius <= py <= hi + radius

    if ay == by:
        lo, hi = sorted((ax, bx))
        return abs(py - ay) <= radius and lo - radius <= px <= hi + radius

    return True


def path_blocked(path, rects) -> bool:
    """折线路径是否有任意一段穿过元件（`path` 是点序列，含起止点）。"""

    for start, end in zip(path, path[1:]):
        for rect in rects:
            if _segment_hits(rect, start, end):
                return True

    return False


def _detour_candidates(start, end) -> list:
    """给一对点生成绕行候选（每条都是完整点序列，含起止点，且全正交）。"""

    sx, sy = start
    ex, ey = end

    if (sx, sy) == (ex, ey):
        return []

    if sy == ey or sx == ex:                 # 同行/同列：先试直线
        candidates = [[start, end]]
    else:
        # 先「沿起始轴走」再拐（水平优先）：母线/滤波轨道的起点通常就在
        # 轨线高度上，这样优先保持长横线在轨道上，而不是先钻进元件行
        # （V8.4：中性轨曾先横穿 RC 电阻本体）。
        candidates = [[start, (ex, sy), end], [start, (sx, ey), end]]

    # U 形绕行：先离开两端元件，再横过去/竖过去，最后回到目标
    for step in DETOUR_STEPS:
        for sign in (1, -1):
            mid = sy + sign * step
            candidates.append([start, (sx, mid), (ex, mid), end])

    for step in DETOUR_STEPS:
        for sign in (1, -1):
            mid = sx + sign * step
            candidates.append([start, (mid, sy), (mid, ey), end])

    return candidates


def route_avoiding(start, positions: dict, directions: dict, kinds: dict,
                   dst_key: str, *, error=RoutingError, skip=(),
                   end=None, allow=()) -> tuple:
    """从 `start` 到 `dst_key` 元件的正交路径，**尽量绕开其它元件**。

    为什么「正交 + 不压折点」还不够（V7.12 实测）
    --------------------------------------------
    三相逆变器结构层重建后 lint 已经全清（error 0），但 `plecs.simulate`
    仍然报 `Fault -32500: Unconnected terminals overlapped by other elements`：
    `Cf_ab:1` 到 `R_ca:1` 的水平线从 (2420,965) 一路走到 (2970,965)，
    **中间正压着 Cf_ca(2820,965)**。原模型用嵌套链（串行分叉）天然避开，
    通用路由器走平铺就必须自己绕过去。

    实现是「候选路径族 + 冲突计数」：先试直线/L 形，再按 `DETOUR_STEPS`
    逐步加大绕行幅度；取第一条零冲突的，全都有冲突时取冲突最少的。
    返回点序列的**最后一点是目标元件位置**，写 `Points` 时要把它去掉。
    """

    if dst_key not in positions:
        raise error("布线找不到元件 %r 的坐标" % (dst_key,))

    end = tuple(positions[dst_key]) if end is None else tuple(end)
    # 有 allow 时限只剔除显式 skip：目标元件本体仍参与避障，只在它自己的
    # 端子附近放行；否则会为了「到达目标端子」直接从目标元件身体里穿过去。
    obstacles = obstacle_entries(positions, directions, kinds,
                                 skip=set(skip) | (set() if allow
                                                   else {dst_key}))

    # allow = [(元件名, 端子坐标), ...]：本网端子附近放行（母线本来就要经过
    # 这些端子），但同一元件的「身体」仍然不能穿（V8.4）。
    allowed = {}

    for component, point in allow:
        allowed.setdefault(component, []).append(tuple(point))

    def near_allowed(component, segment) -> bool:
        for point in allowed.get(component, ()):
            if _point_near_segment(point, segment, radius=14):
                return True

        return False

    best = None
    best_hits = None

    for path in _detour_candidates(tuple(start), tuple(end)):
        # 端点（真实端子）与拐点一律不吸附网格：吸附会把共线关系破坏成
        # 1 格斜线，PLECS 为此再补线，表现为大跨度飞线（V8.4 根因修复）。
        snapped = [(int(round(x)), int(round(y))) for x, y in path]

        hits = 0

        for left, right in zip(snapped, snapped[1:]):
            for component, rect in obstacles:
                if not _segment_hits(rect, left, right):
                    continue

                if near_allowed(component, (left, right)):
                    continue

                hits += 1

        if hits == 0:
            return tuple(snapped)

        if best_hits is None or hits < best_hits:
            best, best_hits = snapped, hits

    return tuple(best)


def relative_points(trunk, route) -> tuple:
    """把「从根端子出发的完整折线」换算成「从主干终点出发的分支折线」。

    PLECS 的 `Branch` 折点是相对**父级终点**继续走的：`Connection` 顶层
    `Points` 是主干，Branch 只写自己那一段。所以与主干重合的前缀要剥掉，
    剥完为空说明这一枝与主干共线，直接省掉 `Points`（真实模型里大量这么写）。
    """

    if trunk and tuple(route[:len(trunk)]) == tuple(trunk):
        return tuple(route[len(trunk):])

    return tuple(route)


def route_net(positions, directions, terminals, *, error=RoutingError,
              kinds=None) -> tuple:
    """一条网 → `(主干折点, [(目标端子, 分支折点), ...])`。

    `terminals` 是 `[(元件名, 端子号), ...]`，**第一个当根**、第二个当主目标、
    其余降为 `Branch`——顺序由调用方决定（网络式写法里就是用户给的顺序）。

    给了 `kinds`（`{元件名: 元件类型}`）就走**避障**路由（`route_avoiding`，
    见那里记录的实测原因）；不给则退回只保证正交的轻量实现——两者的区别只在
    「会不会主动绕开挡在中间的元件」，折点语义完全一致。

    折点算不出来（缺坐标 / 坐标重合）时抛 `error`；调用方**不该**静默退回
    "无折点"，那正是 R1 幽灵线的来源。
    """

    pairs = list(terminals)

    if len(pairs) < 2:
        raise error("一条网至少要 2 个端子才能布线，收到 %d 个" % len(pairs))

    root_key = pairs[0][0]
    main_key = pairs[1][0]

    if kinds is None:
        trunk = route_points(positions, directions, root_key, main_key,
                             error=error)
        parent = trunk[-1]
        branches = [((key, port),
                     route_from(parent, positions, directions, key,
                                error=error))
                    for key, port in pairs[2:]]
        return trunk, branches

    # 本网端子附近放行（母线要经过自己的端子），但元件本体仍要绕开（V8.4）。
    allow = [
        (component, terminal_xy(component, port, positions, directions, kinds))
        for component, port in pairs
    ]

    # 主干：从根「端子」出发到主目标「端子」，绕开挡路的元件
    root_xy = terminal_xy(root_key, pairs[0][1], positions, directions, kinds)
    main_xy = terminal_xy(main_key, pairs[1][1], positions, directions, kinds)
    trunk_path = route_avoiding(root_xy, positions, directions,
                               kinds, main_key, error=error,
                               skip=(), end=main_xy, allow=allow)
    trunk = tuple(trunk_path[1:-1])

    # 顶层一个 Points 都没有时，lint R1（幽灵线）就会判定成立——PLECS 保存时
    # 会写出 `Points [565, 0; 0, 0]` 这种退化折点，图上出现贯穿全图的线。
    #
    # 但**只有存在 Branch（多路节点）时才需要顶层 Points**：单个 DstComponent
    # 的直线连接原模型一律不写 Points（三相逆变器里 6 条栅极信号线、
    # `Vm_dc:3 → OUT_VBUS` 全是这样）。给这类短直线硬加一个折点，折点会落在
    # 起端元件的端子上，PLECS 直接判成
    # `Unconnected terminals overlapped by other elements`（实测，绿色高亮就
    # 停在 G_aH 的端子处）。
    #
    # 另外补点必须发生在算 `parent` **之前**：PLECS 的 Branch 从顶层 Points 的
    # 最后一个点出发，parent 拿错就会让分支坐标与文件里的实际起点错位、拼出
    # 斜线（V7.12 实测：`Cf_ab:2 → R_ab:2` 因此成了 (2420,970)→(2570,725)）。
    has_branches = len(pairs) > 2

    if not trunk and has_branches:
        (sx, sy), (ex, ey) = trunk_path[0], trunk_path[-1]
        # 中点也不能吸附：它要同时位于两端点的正交路径上（V8.4）。
        trunk = ((int(round((sx + ex) / 2)),
                  int(round((sy + ey) / 2))),)

    if not trunk:
        return (), []

    # 分支从「主干最后一个折点」出发
    parent = trunk[-1]

    # 分支从「主干最后一个折点」出发
    parent = trunk[-1]

    branches = []

    for key, port in pairs[2:]:
        branch_xy = terminal_xy(key, port, positions, directions, kinds)
        segment = route_avoiding(parent, positions, directions, kinds, key,
                                 error=error, skip=(), end=branch_xy,
                                 allow=allow)
        branches.append(((key, port), tuple(segment[1:-1])))

    return trunk, branches


def describe_geometry(positions, directions) -> str:
    """布线几何的简短说明（写进构建日志用）。"""

    if not positions:
        return "无元件坐标，跳过布线"

    vertical = sum(1 for key in positions
                   if (directions.get(key) or "").lower() in ("up", "down"))

    return ("%d 个元件参与布线（竖直 %d / 水平 %d）；"
            "折点对齐 %d 网格，避开半尺寸 竖直%s 水平%s"
            % (len(positions), vertical, len(positions) - vertical, GRID,
               BOX_HALF_VERTICAL, BOX_HALF_HORIZONTAL))
