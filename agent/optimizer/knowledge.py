"""电力电子控制知识库（V4.1）：把 PI 整定所需的控制知识固化进代码。

设计原则（对应任务「不要把所有知识塞进一个超长 Prompt」）：
    - 公式与数值计算  → agent/optimizer/pi_calculator.py（可执行、可测试）
    - 控制知识        → 本模块（结构化条目，可按需筛选后注入 Prompt / 日志）
    - Agent 职责      → 只负责「按指标做诊断与决策」，知识由本模块提供

每条知识包含：
    id / title / tags / statement（结论）/ implication（对整定的直接影响）

用法：
    from agent.optimizer import knowledge
    knowledge.render(tags=("tuning",))            # 逐行文本（写日志）
    knowledge.prompt_block(tags=("tuning",))      # 注入 LLM 上下文的文本块
    knowledge.diagnosis_hint("oscillation")       # 针对某类问题的知识
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# 知识条目（全部为「可检验的结论 + 对调参的影响」，不写空话）
# ---------------------------------------------------------------------------

ENTRIES: list = [
    {
        "id": "pi_basics",
        "title": "PI 控制器基本原理",
        "tags": ("theory", "tuning"),
        "statement": "Kp 提供与误差成正比的即时作用，决定穿越频率（带宽/响应速度）"
                     "并影响相位裕度；Ki 累加历史误差以消除稳态误差，但会引入"
                     "−90° 相位滞后，过大必然导致超调与低频振荡；Kd 放大开关噪声，"
                     "本任务固定为 0。",
        "implication": "要更快 → 提 Kp（但会降相位裕度）；要消静差 → 加 Ki；"
                       "出现低频摆动 → 先降 Ki，再考虑降 Kp。",
    },
    {
        "id": "cascade",
        "title": "电压外环 + 电流内环的级联关系",
        "tags": ("theory", "tuning"),
        "statement": "电压外环的输出是电流内环的参考值；内环必须远快于外环，"
                     "外环才可把内环近似成单位增益。工程判据：fc_v ≤ fc_i/5，"
                     "常见取 1/10；本模型默认 fc_i=1 kHz、fc_v=100 Hz。",
        "implication": "外环振荡而内环正常 → 调外环；内环本身振荡/电流纹波大 → "
                       "先调内环；不要同时大幅改两个环，否则无法归因。",
    },
    {
        "id": "crossover_gain",
        "title": "穿越频率与 PI 参数的关系",
        "tags": ("theory", "formula"),
        "statement": "对一阶对象 X/(1+sτ)，PI 的零点抵消对象极点后，"
                     "Kp ≈ 2π·fc·X 且 Ki = Kp/τ，即穿越频率由 Kp 线性决定。"
                     "本项目的两组公式即由此而来（见 pi_calculator 模块）："
                     "电流环 Kp=2πfc_i·L/V_drive、Ki=Kp·r/L；"
                     "电压环 Kp=2πfc_v·C、Ki=Kp/(R·C)。",
        "implication": "想按比例改带宽，就按同比例改 Kp 与 Ki（保持 Ki/Kp 不变）；"
                       "只改 Ki 会移动零点，改变的是阻尼而不是带宽。",
    },
    {
        "id": "inductor_effect",
        "title": "电感 L 与 ESR r 对电流环的影响",
        "tags": ("theory", "plant"),
        "statement": "L 越大电流上升越慢，同样带宽需要更大的 Kp（Kp ∝ L）；"
                     "PI 零点位置由 r/L 决定（Ki/Kp = r/L），r 很小时零点很低，"
                     "积分作用在相当宽的频段内都接近纯积分，容易积累相位滞后。",
        "implication": "电流响应太慢 → 提 Kp（但受 fc_i ≤ fsw/10 限制）；"
                       "电流出现低频摆动且 r 很小 → 优先降 Ki。",
    },
    {
        "id": "capacitor_effect",
        "title": "母线电容 C 对电压环的影响",
        "tags": ("theory", "plant"),
        "statement": "Kp_v ∝ C：电容越大，同样 Kp 提供的等效电流指令越小，"
                     "需要更大 Kp；Ki_v = Kp_v/(R·C)，零点 1/(2πRC) 由负载与电容"
                     "共同决定。C 同时是母线纹波与抗扰动的储能来源。",
        "implication": "母线电压响应迟滞、恢复慢 → 先看 Ki_v 是否过小；"
                       "母线纹波大但平均值正常 → 属于开关纹波，不是 PI 问题。",
    },
    {
        "id": "load_effect",
        "title": "负载等效电阻 R 的影响",
        "tags": ("theory", "plant"),
        "statement": "R 越小（负载越重）→ 电压环零点 1/(2πRC) 越高 → Ki_v 越大；"
                     "同时相同 Kp_v 下同样的电压误差对应更大的功率缺额。"
                     "恒功率负载具有负阻特性，会降低母线阻尼，实际比阻性负载更易振荡。",
        "implication": "空载/轻载下稳定的参数，满载时可能振荡；"
                       "若负载电阻取自元件参数，必须用实测功率交叉校验。",
    },
    {
        "id": "buck_vs_boost",
        "title": "升压与降压模式下控制对象的变化",
        "tags": ("theory", "plant", "boundary"),
        "statement": "buck（降压）：∂iL/∂d = Vin/L，对象无右半平面零点；"
                     "boost（升压）：∂iL/∂d = Vout/L，且存在右半平面零点 "
                     "f_RHP = R(1−D)²/(2πL)。RHP 零点带来额外相位滞后，"
                     "穿越频率必须显著低于它（本项目要求 f_RHP ≥ 2·fc_i），"
                     "且不能用普通 PI 补偿。DCM 下对象增益与负载强相关，"
                     "本节公式（CCM 平均模型）不再适用。",
        "implication": "双向变换器在升压/降压切换时，电流环增益随 Vin/Vout 变化，"
                       "同一组 PI 在两种模式下的实际带宽不同；"
                       "若实测显示电流环偏激进，可按 Vout/Vin 比例折算 Kp_i。",
    },
    {
        "id": "feedback_sign",
        "title": "反馈方向与符号约定",
        "tags": ("theory", "boundary"),
        "statement": "电压环反馈取正误差（Vref − Vbus），电流环误差取 iRef − iL；"
                     "若控制链中还有 Gain(K=−1) 之类的反号环节，环路等效极性会被"
                     "翻转：此时「增大 Kp」在时域上可能表现为相反的趋势。"
                     "整定前必须用 RPC 读清 Sum/Gain 的接法与符号。",
        "implication": "调整方向与预期相反时，先怀疑符号/接法，而不是继续加增益；"
                       "本项目已用 RPC 确认电流误差为 iRef − iL、电压环输出经 K=-1 "
                       "反号后作为电流参考。",
    },
    {
        "id": "saturation",
        "title": "限幅与抗积分饱和缺失的影响",
        "tags": ("theory", "boundary", "tuning"),
        "statement": "PI 输出最终映射为占空比，物理上只能是 [0,1]；若 up_limit/"
                     "low_limit 为 ±inf 且 aw_method=none，饱和期间积分项继续累积"
                     "（windup），退出饱和时会产生大幅超调甚至反向冲击。",
        "implication": "启动超调明显而小信号指标正常 → 典型 windup："
                       "降 Ki（减小累积速率）或提高 Kp（加快退出饱和）；"
                       "本任务不允许改限幅配置，只能用 Kp/Ki 间接抑制。",
    },
    {
        "id": "theory_vs_sim",
        "title": "理论整定值和仿真最优值的区别",
        "tags": ("theory", "tuning", "boundary"),
        "statement": "理论公式基于 CCM 平均模型、理想元件、内环单位增益假设，给出的是"
                     "「小信号带宽 + 相位裕度」意义上的初值；真实仿真包含开关纹波、"
                     "死区、占空比饱和、积分饱和、离散采样与两环耦合，"
                     "因此最优参数通常在理论值的 0.3~3 倍区间内偏移。",
        "implication": "理论值只用于起点；不要反复重算公式，也不要照抄理论值当结论；"
                       "最终参数必须由真实仿真指标决定。",
    },
    {
        "id": "metrics_reading",
        "title": "如何看超调 / 振荡 / 响应速度 / 稳态误差",
        "tags": ("tuning", "metrics"),
        "statement": "本项目判据全部建立在「1 个开关周期时间加权均值」的低通序列上："
                     "超调 = 低通峰值相对 Vref 的百分比；振荡 = 尾段低通峰峰值与符号"
                     "翻转次数（与开关纹波区分）；响应速度 = 10%→90% 上升时间与进入"
                     "±2% 带的调节时间；稳态误差 = 尾段低通均值相对 Vref 的偏差。",
        "implication": "先看是否可行（不振荡/不超限/有静差），再谈快慢；"
                       "纹波大但均值正确 → 不是 PI 问题；"
                       "尾段仍有缓慢上升/下降趋势 → 积分不足或仍在饱和。",
    },
    {
        "id": "transient_vs_oscillation",
        "title": "启动瞬态与持续振荡的区分",
        "tags": ("tuning", "metrics", "boundary"),
        "statement": "短仿真窗口（数十毫秒）内母线还没到设定点，尾段的大幅波动属于"
                     "启动瞬态；真正的振荡表现为「在设定点附近持续等幅/增幅摆动」或"
                     "「偏离目标且发散」。判振荡必须结合尾段均值是否已在目标带内。",
        "implication": "短窗口内看到波动先看均值是否已接近 Vref，不要立刻判失稳；"
                       "但若 |iL| 或母线电压触及硬限，仍必须立即停止。",
    },
    {
        "id": "search_strategy",
        "title": "自主调参的搜索策略",
        "tags": ("tuning", "strategy"),
        "statement": "参数空间只有 4 维且强相关（Kp 与 Ki 大致沿「零点固定」方向耦合）。"
                     "有效策略：一次只动一个环；单步幅度控制在 2~3 倍以内；"
                     "方向由「当前最主要的问题」决定；某方向连续变差就换方向；"
                     "不重复已试过的组合；先满足可行性再优化速度。",
        "implication": "每轮必须给出：诊断（哪个指标最差）→ 动作（哪个环、多少倍）"
                       "→ 预期（哪个指标会改善、哪个可能变差）。",
    },
    {
        "id": "anti_windup_workaround",
        "title": "无限幅条件下的整定规避手段",
        "tags": ("tuning", "strategy"),
        "statement": "不能改限幅时，可用参数层面缓解：较小 Ki 降低积分累积速度；"
                     "较大 Kp 让误差快速转为输出、缩短饱和时间；外环 Ki 过大是"
                     "启动超调最常见的原因。",
        "implication": "启动电流峰值过大 → 优先降电压环 Ki（必要时同时降电流环 Ki），"
                       "而不是继续加 Kp。",
    },
]

# 常用筛选组合（按阶段注入，避免一次性塞满 Prompt）
PRESETS = {
    "theory": ("theory", "formula", "boundary"),
    "tuning": ("tuning", "metrics", "strategy"),
    "diagnosis": ("tuning", "metrics", "boundary"),
}

_BY_ID = {item["id"]: item for item in ENTRIES}


# ---------------------------------------------------------------------------
# 查询与渲染
# ---------------------------------------------------------------------------

def select(tags=None, ids=None) -> list:
    """按 tag 或 id 筛选条目（tags 为「任一命中」，ids 精确匹配）。"""

    chosen = []

    for item in ENTRIES:
        if ids and item["id"] in ids:
            chosen.append(item)
        elif tags and set(item["tags"]) & set(tags):
            chosen.append(item)

    return chosen


def get(entry_id: str) -> dict | None:
    """按 id 取单条知识。"""

    return _BY_ID.get(entry_id)


def render(tags=None, ids=None, indent: str = "  ") -> list:
    """逐行文本（写日志 / 摘要用）。"""

    lines = []

    for item in select(tags, ids):
        lines.append("%s【%s】%s" % (indent, item["title"], item["statement"]))
        lines.append("%s→ 对整定的影响：%s" % (indent, item["implication"]))

    return lines


def prompt_block(tags=None, ids=None) -> str:
    """注入 LLM 上下文的知识块（结构化、可筛选、不是超长 Prompt）。"""

    items = select(tags, ids)

    if not items:
        return ""

    parts = ["可用的电力电子控制知识（由项目知识模块提供，"
             "引用时以其中的判据为准，不要引入未给出的结论）："]

    for item in items:
        parts.append("- [%s] %s\n  影响：%s"
                     % (item["title"], item["statement"], item["implication"]))

    return "\n".join(parts)


def diagnosis_hint(primary_issue: str) -> str:
    """把「主要问题」映射到对应知识条目（供 Agent 自查与日志使用）。"""

    mapping = {
        "overshoot": ("saturation", "anti_windup_workaround", "pi_basics"),
        "settling": ("crossover_gain", "load_effect", "search_strategy"),
        "current_peak": ("saturation", "anti_windup_workaround",
                         "inductor_effect"),
        "oscillation": ("transient_vs_oscillation", "pi_basics", "cascade"),
        "ss_error": ("pi_basics", "capacitor_effect", "load_effect"),
        "ripple": ("metrics_reading", "capacitor_effect"),
    }

    ids = mapping.get(str(primary_issue or "").strip().lower(), ())

    return prompt_block(ids=ids) if ids else ""


def ids() -> list:
    """全部条目 id（便于测试与 CLI 列表）。"""

    return [item["id"] for item in ENTRIES]

