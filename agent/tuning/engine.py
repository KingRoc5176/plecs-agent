"""V4.0 自主整定引擎：LLM 决策 + 数值约束 + 真实 PLECS 仿真闭环。

一次整定的完整流程（每一步都真实执行，不在代码里假装结果）：

    1. 重载模型：close → load → get 校验（禁止 save）
    2. 理论 PI 计算（可选，use_theory）：读模型真实 L/r/C/R/Vin/fsw → 公式初值 →
       写入两个 PI 并回读确认（关闭时回到 1/1/0）
    3. 静态安全检查：PI 限幅/抗饱和、PWM 占空比有效区间、反馈方向
    4. 分阶段短时试运行（0.02 s → 0.05 s → 0.1 s → 1 s），异常立即停
    5. 主循环：LLM 看指标 → 给下一组 Kp/Ki → 约束检查 → 写入回读 →
       仿真 → 三通道指标 → 评价 → 更新历史最优 / 回退
    6. 收尾：写入历史最优 → 回读 → 完整 1 s 复现 → 汇总落盘
"""

from __future__ import annotations

import asyncio
import json
import math
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..llm_client import LLMClient, LLMError
from ..optimizer import (ExperimentMemory, PIFormulaError, compute_pi, knowledge,
                         read_circuit, render_circuit, render_result)
from .advisor import NumericAdvisor
from .bridge import BridgeError, PlecsBridge
from .metrics import Goals, analyse, evaluate, is_better, resolve_channels
from .metrics import I_CH, V_CH, LV_CH
from .params import (GuardError, ParamSet, bound_violations, clamp_to_bounds,
                     diff_text, is_duplicate, parse_params)
from .records import TaskStore, new_task_id


SYSTEM_PROMPT = """你是 PLECS 双闭环 PI 整定 Agent，正在对**真实的开关变换器模型**做闭环整定。

控制结构（已通过 PLECS RPC 读取确认，不要凭空改写）：
- 电压外环：Continuous PID "Controller1"，反馈是高压母线 VHV（channel 1，Tag Vh），参考 context.goals.v_ref；
- 电压环输出经 Gain(K=-1) → Manual Switch(on) → Sum(+) 输入，Sum 的负极接电感电流 iL（Tag IL），
  Sum 输出即电流环参考；
- 电流内环：Continuous PID "Controller"，输入为电流误差，输出送 Comparator 与三角波比较产生占空比
  （有效占空比区间见 context.measured_facts.pwm）；
- 两个 PI 均为 up_limit=inf / low_limit=-inf / aw_method=none：**无输出限幅、无抗积分饱和**；
  因此 PI 输出超出有效占空比区间就等价于饱和，容易造成电流冲击与振荡；
- 只能调 Kp/Ki，Kd 固定 0，且必须是有限正数。

可用能力（已固化在项目代码里，直接使用，不要自己推导公式）：
- context.formulas + context.theory：由 agent/optimizer/pi_calculator.py 用真实电路参数算出的
  公式、初值、单位与适用条件（理论初值不是最优解：它只保证小信号带宽，不考虑饱和、抗饱和与开关纹波）；
- context.knowledge：由 agent/optimizer/knowledge.py 提供的控制知识条目，判据以它为准；
- context.prior_experiments：同一模型的历史实验记忆（agent/optimizer/memory.py 持久化）。

你的职责（每一轮都必须做）：读真实指标 → 诊断当前最主要的性能问题 → 决定这一轮调哪个环、
调多少 → 给出**具体**的电压环 Kp/Ki 与电流环 Kp/Ki → 说明依据与预期效果。

硬性输出要求：
1. 只输出一个 JSON 对象，不要 Markdown 代码块、不要任何解释性前后缀。
2. JSON 字段：
   {"analysis": "对上一轮结果的定量诊断",
    "primary_issue": "overshoot|settling|current_peak|oscillation|ss_error|ripple|none",
    "adjust_scope": "voltage|current|both",
    "voltage": {"kp": 数值, "ki": 数值},
    "current": {"kp": 数值, "ki": 数值},
    "strategy": "这一轮为什么这样调，相对上一轮的变化倍率",
    "expected_effect": "预期指标怎么动",
    "confidence": 0~1,
    "stop": true/false}
3. 参数必须在题目给出的边界内，且不能与“已试参数”重复。
4. 不要编造未测量的数据；引用数值时必须来自给定的真实指标。
5. 只做你能用数据解释的调整；某方向历史上变差就换方向，不要机械重复同一方向。
6. 若当前参数已满足全部目标且难以再改进，把 stop 设为 true 并说明理由。"""


@dataclass
class TunerSettings:
    """一次整定任务的全部外部设置。"""

    project_root: Path
    model_name: str
    model_file: str
    ctrl_voltage: str
    ctrl_current: str
    runs_dir: Path
    base_dir: Path
    task_id: str = field(default_factory=new_task_id)

    goals: Goals = field(default_factory=Goals)
    initial: ParamSet = field(default_factory=lambda: ParamSet(1.0, 1.0, 1.0, 1.0))

    full_stop_s: float = 1.0
    safety_stages: tuple = (0.02, 0.05, 0.1)
    precheck_stop_s: float = 0.05
    max_step_s: float | None = None

    # 候选评分窗口（V8.0，默认 0.0 = 关闭，行为与 V7.x 完全一致）
    #
    # 实测（2026-11-10，单相全桥整流_layout，暖机后）：
    #     0.05 s → 1.0 s   耗时 0.4 → 17.5 s（近似线性，约 16.5 s / 秒仿真）
    # 所以把「候选评分」跑在短窗口上，是整定提速的唯一大杠杆。
    #
    # 安全边界（不会让短窗口影响最终结论）：
    #   * 只在 >0 且 < full_stop_s 时生效，否则仍跑完整窗口；
    #   * finalize() 始终用 full_stop_s 做完整复现，并与历史最优做一致性比对；
    #   * 候选轮不落盘（persist="none"），波形留在内存供 analyze/plot 使用。
    scoring_stop_s: float = 0.0

    # 短窗口复核（V8.1）：短窗口只能当粗筛。metrics.evaluate 的「窗口内是否
    # 稳定」判据对短窗口更严，可能把「0.5 s 才稳」的候选误判为未稳而淘汰
    # （方向保守，不会把坏的说成好的），但**排序**可能与完整窗口不一致。
    # 所以 tune 结束后对短窗口排名前 N 名各跑一次完整窗口，用完整窗口重排。
    #   0 = 不复核（最快，只靠 finalize 复核 best，可能错过真正最优）
    #   N = 复核前 N 名（第 1 名与 finalize 的完整复现重合，会命中仿真缓存，
    #       实际只多跑 N-1 次完整仿真）
    # 候选本来就跑在完整窗口上（scoring 关闭）时本项自动跳过。
    verify_top_k: int = 2

    # warm start（V8.1）：按电路指纹复用历史「已达标」的最优 PI 作为起始参数
    #   "off"  —— 不用（默认，行为与 V8.0 完全一致）
    #   "auto" —— 指纹命中才用；电路参数不全或未命中则保持理论初值，绝不猜
    # 命中后仍走完整流程（分阶段安全试运行 → 基准 → 搜索 → 完整复核）；
    # 历史参数没通过安全试运行就立刻退回理论初值并如实记录。
    warm_start: str = "off"

    max_candidates: int = 20
    max_safety_iters: int = 3
    max_no_improve: int = 6
    max_consecutive_aborts: int = 3
    max_llm_failures: int = 3
    llm_retries: int = 2
    min_rounds: int = 3

    reload_model: bool = True

    # 理论 PI 计算阶段（V4.1）
    use_theory: bool = False
    fc_i_hz: float = 1000.0
    fc_v_hz: float = 100.0
    vin_v: float | None = None
    theory_components: dict | None = None
    op_run_id: str | None = None
    plant: str = "vin"          # 电流环参考电压："vin"（默认）/"vout"（升压 CCM）

    # 实验记忆（V4.1，持久化到 JSONL，重启后可读）
    memory_path: Path | None = None

    # 原始目标描述（一句话目标，来自用户输入）
    goal_text: str = ""


class TunerError(RuntimeError):
    """整定无法继续（配置/安全/工具失败）。"""


def _params_from_dict(data: dict) -> ParamSet | None:
    """从记录里的 params_after 还原 ParamSet；缺项一律返回 None。"""

    try:
        return ParamSet(float(data["voltage"]["kp"]),
                        float(data["voltage"]["ki"]),
                        float(data["current"]["kp"]),
                        float(data["current"]["ki"]))

    except (KeyError, TypeError, ValueError):
        return None


class AutoTuner:
    """双闭环 PI 自主整定引擎。"""

    def __init__(self, settings: TunerSettings, config, llm: LLMClient,
                 log, bridge=None) -> None:
        """bridge 非空时直接使用它（由调用方决定 MCP 通道）。

        CLI（agent/auto_tuner.py）不传 bridge，行为与 V4.x 完全一致：
        默认由这里用 PlecsBridge(config, ...) 自建通道。
        从 MCP Server 内部发起整定时（plecs_tune_pi）会传入一个注入了
        进程内适配器的 PlecsBridge，避免再拉起一个 MCP Server 子进程。
        """

        self.s = settings
        self._config = config
        self._llm = llm
        self._log = log
        self._bridge = bridge or PlecsBridge(config, settings.model_name,
                                             settings.runs_dir, log=log)
        self._store = TaskStore(settings.base_dir, settings.task_id)
        self._advisor = NumericAdvisor()
        self._memory = ExperimentMemory(settings.memory_path)

        self.records: list = []
        self.tried: list = []
        self.best: dict | None = None
        self.current: ParamSet | None = None
        self.baseline_ok = False
        self.candidate_sims = 0
        self.safety_sims = 0
        self.no_improve = 0
        self.consecutive_aborts = 0
        self.llm_failures = 0
        self.stop_reason = ""
        self.notes: list = []
        self._started_at = time.strftime("%Y-%m-%d %H:%M:%S")
        self._model_params: dict = {}
        self._pre_state: dict = {}
        self._safety_report: dict = {}
        self.theory: dict | None = None

        # V8.1：理论初值单独留一份，warm start 命中后若安全试运行不通过，
        # 要能精确退回理论初值（self.s.initial 已被历史参数覆盖）。
        self.theory_params: ParamSet | None = None
        self._warm_start_report: dict = {}
        self._verify_report: dict = {}

        # V8.1：本次整定内的仿真缓存与时间账。
        # 缓存键含 persist——避免把 persist="none"（无文件）的结果当成
        # persist="full"（有归档证据）复用，否则最终交付就没有真实波形了。
        self._sim_cache: dict = {}
        self._sim_time_s = 0.0
        self._sim_count = 0
        self._wall_start = time.perf_counter()

        # V7.4：本次会话实测到的通道映射（由 run 的通道语义推导）
        # 键为 i_ch / v_ch / lv_ch；空字典表示语义不可用、已退回 V3.3 硬编码。
        self._channel_map: dict = {}
        self._channel_notes: list = []
        self._channel_notes_logged = False

    # --------------------------------------------------
    # 小工具
    # --------------------------------------------------

    def _info(self, text: str) -> None:
        self._log.info(text)

    def _init_label(self) -> str:
        """起始参数来源的简短标签（warm start / 理论初值 / 1/1/0 / 指定值）。"""

        warm = self._warm_start_report or {}

        if warm.get("available") and not warm.get("rejected"):
            return "warm start（历史已达标参数）"

        if self.s.use_theory:
            return "理论初值"

        if self.s.initial.key() == (1.0, 1.0, 1.0, 1.0):
            return "初始 1/1/0"

        return "指定起始参数"

    def _initial_conclusion(self) -> str:
        warm = self._warm_start_report or {}

        if warm.get("available") and not warm.get("rejected"):
            return ("初始参数来自 warm start：电路指纹 %s 命中历史 task %s 的"
                    "已达标结果，参数 %s 已通过本次分阶段安全试运行。"
                    % (warm.get("fingerprint"), warm.get("chosen_task_id"),
                       self.s.initial.describe()))

        if warm.get("rejected"):
            return ("warm start 命中的历史参数未通过安全试运行（%s），"
                    "已退回%s：%s。"
                    % (warm["rejected"].get("reason"), self._init_label(),
                       self.s.initial.describe()))

        if self.theory:
            return ("初始参数来自理论公式计算（agent/optimizer/pi_calculator.py 用"
                    "模型读取的 L/r/C/R/Vin 按 Kp=2πfc·X、Ki=Kp·X 计算，"
                    "不是历史人工参数）：%s。" % self.s.initial.describe())

        return "初始参数由 RPC 写入并回读确认：%s。" % self.s.initial.describe()

    def _rule(self, title: str) -> None:
        self._log.rule(title)

    @staticmethod
    def _fmt_pi(data: dict) -> str:
        return "kp=%s ki=%s kd=%s limit=[%s, %s] aw=%s" % (
            data.get("kp"), data.get("ki"), data.get("kd"),
            data.get("low_limit"), data.get("up_limit"), data.get("aw_method"))

    async def _read_params(self) -> ParamSet:
        v = await self._bridge.read_pi(self.s.ctrl_voltage)
        i = await self._bridge.read_pi(self.s.ctrl_current)

        return ParamSet(float(v["kp"]), float(v["ki"]),
                        float(i["kp"]), float(i["ki"]))

    # --------------------------------------------------
    # 步骤 1~2：重载 + 初始参数
    # --------------------------------------------------

    async def preflight(self) -> None:
        self._rule("[1] 模型重载（close → load → get）")

        self._pre_state = {"voltage": {}, "current": {}}

        try:
            self._pre_state["voltage"] = await self._bridge.read_pi(
                self.s.ctrl_voltage)
            self._pre_state["current"] = await self._bridge.read_pi(
                self.s.ctrl_current)

        except BridgeError as exc:
            self._info("  [警告] 重载前无法读取当前内存参数（模型可能未打开）：%s"
                       % exc)

        if self._pre_state["voltage"]:
            self._info("  写入前（当前内存）电压环：%s"
                       % self._fmt_pi(self._pre_state["voltage"]))
            self._info("  写入前（当前内存）电流环：%s"
                       % self._fmt_pi(self._pre_state["current"]))

        if self.s.reload_model:
            result = self._bridge.reload_model(self.s.model_file)

            for step in result.get("steps", []):
                self._info("  " + step)

            if not result.get("ok"):
                raise TunerError("模型重载失败：%s" % result.get("reason"))

            self._model_params = result.get("model_params") or {}
        else:
            self._info("  （按参数跳过重载）")
            self._model_params = self._bridge.model_root_params()

        self._info("  模型根：Name=%s TimeSpan=%s MaxStep=%s Solver=%s"
                   % (self._model_params.get("Name"),
                      self._model_params.get("TimeSpan"),
                      self._model_params.get("MaxStep"),
                      self._model_params.get("Solver")))

        if self.s.use_theory:
            self._rule("[2] 起始参数由理论计算阶段给出（本步骤暂不写入 PI）")
            self.current = await self._read_params()
            self._info("  当前内存参数：%s（将被理论计算值覆盖）"
                       % self.current.describe())
            return

        self._rule("[2] 写入初始参数 1/1/0 并回读确认")

        for label, path, kp, ki in (
            ("电压环", self.s.ctrl_voltage, self.s.initial.v_kp,
             self.s.initial.v_ki),
            ("电流环", self.s.ctrl_current, self.s.initial.i_kp,
             self.s.initial.i_ki),
        ):
            outcome = await self._bridge.write_pi(path, kp, ki, 0.0)
            readback = outcome["readback"]

            self._info("  %s 请求 kp=%g ki=%g kd=0 → 回读 kp=%s ki=%s kd=%s（%s）"
                       % (label, kp, ki, readback["kp"], readback["ki"],
                          readback["kd"],
                          "校验通过" if outcome["verified"] else "校验失败"))

            if not outcome["verified"]:
                raise TunerError("%s 初始参数回读与写入不一致，停止。" % label)

        current = await self._read_params()
        self.current = current
        self._info("  回读结果：%s" % current.describe())

        if not _params_close(current, self.s.initial):
            raise TunerError("回读参数与本次起始参数不一致：期望 %s，实际 %s"
                             % (self.s.initial.describe(), current.describe()))

        if current.key() == (1.0, 1.0, 1.0, 1.0):
            self._info("  起点符合 V4.0 要求：两个 PI 均为 1/1/0（未沿用历史优化值）")
        else:
            self._info("  起点为任务指定参数（非 1/1/0），已如实记录到 summary")


    # --------------------------------------------------
    # 步骤 2：理论 PI 计算（读取真实电路参数 → 公式初值）
    # --------------------------------------------------

    async def theory_stage(self) -> dict:
        """从模型读取真实电路参数，用公式算出两组 PI 并写入（含回读校验）。"""

        self._rule("[2] 理论 PI 计算（读取模型真实电路参数 → 公式初值）")

        try:
            circuit = await read_circuit(
                self._bridge, self.s.model_name,
                components=self.s.theory_components,
                vin_override=self.s.vin_v,
                runs_dir=self.s.runs_dir,
                run_id=self.s.op_run_id,
            )

            for line in render_circuit(circuit):
                self._info("  " + line)

            design = compute_pi(
                circuit.to_params(), fc_i_hz=self.s.fc_i_hz,
                fc_v_hz=self.s.fc_v_hz, plant=self.s.plant,
                i_l_measured_a=(None if circuit.op is None else circuit.op.i_l),
                provenance=circuit.sources,
            )

        except PIFormulaError as exc:
            raise TunerError(
                "理论 PI 计算无法完成：%s。这是参数本身的缺口，请补充/确认后重跑"
                "（--vin / --load-comp / --plant），程序不会自行编造参数。" % exc)

        if circuit.warnings:
            design.warnings = list(circuit.warnings) + design.warnings

        for line in render_result(design):
            self._info("  " + line)

        if not design.critical_ok():
            failures = "；".join("%s（%s）" % (c["name"], c["detail"])
                                for c in design.failed() if c.get("critical"))
            raise TunerError("理论计算结果不满足公式适用条件：%s" % failures)

        target = design.params()
        applied = await self._apply_params(target)

        self.s.initial = target
        self.theory_params = target
        self.theory = design.to_dict()
        self.theory["design_params_text"] = target.describe()
        self.theory["topology"] = circuit.topology()
        self.theory["tagged_as"] = ("理论初值（pi_calculator 计算，非历史最优参数）")

        self._info("  理论初值已写入并回读一致：%s"
                   % applied["after"].describe())
        self._info("  知识库：%d 条控制知识可用于后续决策（agent/optimizer/"
                   "knowledge.py，不占用 Prompt 长度）"
                   % len(knowledge.ENTRIES))

        self._save_record("theory", applied["before"], applied["after"], None, {
            "agent_analysis": "理论公式计算得到的初值（未参与仿真评价）",
            "note": "理论初值：fc_i=%.6g Hz / fc_v=%.6g Hz，plant=%s，"
                    "参数来源见 theory.circuit.sources"
                    % (design.fc_i, design.fc_v, design.plant),
            "theory": self.theory,
        })

        return self.theory

    # --------------------------------------------------
    # 步骤 2b：warm start（按电路指纹复用历史已达标参数）
    # --------------------------------------------------

    async def warm_start_stage(self) -> dict:
        """按电路指纹复用历史「已达标」的最优 PI 作为起始参数（V8.1）。

        硬约束（任何一条不满足就保持理论初值）：
          * warm_start 必须显式为 "auto"；
          * 电路参数必须齐全（指纹算不出来就不用，不按模型名猜）；
          * 只复用 success=True 的历史条目；
          * 不做近似匹配、不按比例缩放 —— 那不是复用，是猜；
          * 命中后仍要过分阶段安全试运行，不通过就退回理论初值。
        """

        mode = str(self.s.warm_start or "off").strip().lower()

        if mode != "auto":
            return {"available": False,
                    "reason": "warm_start=%s（未开启，按参数跳过）" % mode}

        theory = self.theory or {}
        circuit = theory.get("circuit") or {}

        report = self._memory.warm_start(
            circuit, theory.get("topology"),
            goals={"v_ref": self.s.goals.v_ref},
            model_name=self.s.model_name)

        self._warm_start_report = report

        if not report.get("available"):
            self._info("  [warm start] 不使用历史参数：%s"
                       % report.get("reason"))
            return report

        chosen = report["candidates"][0]
        quad = chosen["params"]
        target = ParamSet(quad["voltage"]["kp"], quad["voltage"]["ki"],
                          quad["current"]["kp"], quad["current"]["ki"])

        self._info("  [warm start] %s" % report["reason"])

        if chosen.get("v_ref_delta_pct"):
            self._info("  [warm start] 注意：历史目标 Vref 与本次相差 %.3f%%，"
                       "参数只作起点，最终以本次完整窗口复核为准"
                       % chosen["v_ref_delta_pct"])

        applied = await self._apply_params(target)
        self.s.initial = target

        settle = (chosen.get("objectives") or {}).get("settle_s")

        self._save_record("warm_start", applied["before"], applied["after"],
                          None, {
            "decision_source": "warm_start",
            "agent_analysis": ("电路指纹 %s 命中历史已达标记录，直接用其最终"
                               "参数作为起始参数" % report["fingerprint"]),
            "note": ("来源 task %s（模型 %s，历史调节时间 %s ms）；"
                     "该参数仍需通过分阶段安全试运行与完整窗口复核"
                     % (chosen["task_id"], chosen.get("model_name"),
                        "不可用" if settle is None
                        else "%.3f" % (settle * 1000.0))),
            "warm_start": {"fingerprint": report["fingerprint"],
                           "task_id": chosen["task_id"],
                           "candidates": len(report["candidates"]),
                           "matched": report.get("matched")},
        })

        return report

    # --------------------------------------------------
    # 步骤 3：静态安全检查（只读）
    # --------------------------------------------------

    async def _optional_component(self, name: str) -> dict:
        """读「结构探查」用元件（载波 / Gain / Manual Switch / Sum）。

        这几个元件名来自 V4.x 针对双向DCDC 的控制结构；换一种拓扑（例如
        PFC 整流器）时命名完全不同。此处按「能读就读、读不到就跳过该项检查」
        处理，并在安全报告里如实写明「未探查到」，绝不填默认值冒充真实结构。
        """

        path = self.s.model_name + "/" + name

        try:
            return await self._bridge.get_component(path)

        except Exception as exc:                                   # noqa: BLE001
            self._info("  [结构探查] %s 不可读（%s: %s），该项检查跳过"
                       % (path, type(exc).__name__, str(exc)[:120]))

            return {}

    async def static_safety_check(self) -> dict:
        """检查 PI 限幅/抗饱和、PWM 有效占空比区间、反馈方向。"""

        self._rule("[3] 静态安全检查")

        tri = await self._optional_component("Triangular Wave")
        gain = await self._optional_component("Gain")
        switch = await self._optional_component("Manual Switch")
        sum_node = await self._optional_component("Sum")

        pi_v = await self._bridge.read_pi(self.s.ctrl_voltage)
        pi_i = await self._bridge.read_pi(self.s.ctrl_current)

        def unlimited(pi: dict) -> bool:
            return (float(pi.get("up_limit", 0.0)) == float("inf")
                    and float(pi.get("low_limit", 0.0)) == float("-inf"))

        risks = []

        if unlimited(pi_v):
            risks.append("电压环无输出限幅（up_limit=inf, low_limit=-inf），"
                         "积分项可能无限累积")
        if unlimited(pi_i):
            risks.append("电流环无输出限幅，占空比指令可能远离 [0,1]")
        if str(pi_v.get("aw_method", "")).lower() in ("none", "0", "no"):
            risks.append("电压环无抗积分饱和（aw_method=none）")
        if str(pi_i.get("aw_method", "")).lower() in ("none", "0", "no"):
            risks.append("电流环无抗积分饱和（aw_method=none）")

        duty_lo = _as_float(tri.get("Min"))
        duty_hi = _as_float(tri.get("Max"))

        if duty_lo is None or duty_hi is None:
            risks.append("未探查到载波元件（%s/Triangular Wave）：比较器有效"
                         "占空比区间无法确认，限幅是否足够只能靠短时试运行兜住"
                         % self.s.model_name)

        self._info("  电压环：up_limit=%s low_limit=%s aw_method=%s"
                   % (pi_v.get("up_limit"), pi_v.get("low_limit"),
                      pi_v.get("aw_method")))
        self._info("  电流环：up_limit=%s low_limit=%s aw_method=%s"
                   % (pi_i.get("up_limit"), pi_i.get("low_limit"),
                      pi_i.get("aw_method")))
        self._info("  三角波：Min=%s Max=%s f=%s → 比较器线性区（有效占空比）"
                   "= [%s, %s]"
                   % (_g(tri.get("Min")), _g(tri.get("Max")), _g(tri.get("f")),
                      _g(duty_lo), _g(duty_hi)))
        self._info("  Gain K=%s ；Manual Switch=%s ；Sum 输入=%s"
                   % (_g(gain.get("K")), _g(switch.get("SwitchState")),
                      _g(sum_node.get("Inputs"))))
        if sum_node.get("Inputs") is not None:
            self._info("  反馈方向：电压环取 VHV 正误差（Vref−VHV）；电流环误差 = "
                       "iRef−iL（iL 接 Sum 负极），与历史稳态 iL<0 一致")

        kp_v = float(pi_v["kp"])
        ki_v = float(pi_v["ki"])
        kp_i = float(pi_i["kp"])
        ki_i = float(pi_i["ki"])
        e0 = self.s.goals.v_ref

        duty_text = ("[%s, %s]" % (_g(duty_lo), _g(duty_hi))
                     if duty_lo is not None and duty_hi is not None
                     else "未探查到")

        self._info("  量级估算：初始误差≈%.1f V；电压环 Kp=%.4g/Ki=%.4g ⇒ 起手输出"
                   "≈%.1f（稳态所需约 5.7）；电流环 Kp=%.4g/Ki=%.4g ⇒ 电流误差"
                   "≈%.1f A 直接映射成远超 %s 的占空比指令"
                   % (e0, kp_v, ki_v, kp_v * e0, kp_i, ki_i, e0, duty_text))

        for risk in risks:
            self._info("  [风险] " + risk)

        if risks:
            conclusion = ("；".join(risks) + "。%s 下 PI 输出可能不受约束，"
                          "必须先做短时试运行验证" % self._init_label())
        else:
            conclusion = ("限幅与抗积分饱和齐备（占空比映射至 %s），"
                          "静态层面未见控制风险" % duty_text)

        self._safety_report = {
            "pi_voltage": {k: pi_v.get(k) for k in
                           ("kp", "ki", "kd", "up_limit", "low_limit",
                            "aw_method")},
            "pi_current": {k: pi_i.get(k) for k in
                           ("kp", "ki", "kd", "up_limit", "low_limit",
                            "aw_method")},
            "pwm": {"min": tri.get("Min"), "max": tri.get("Max"),
                    "f": tri.get("f"), "gain_k": gain.get("K"),
                    "switch": switch.get("SwitchState"),
                    "sum_inputs": sum_node.get("Inputs")},
            "duty_range": [duty_lo, duty_hi],
            "risks": risks,
            "conclusion": conclusion,
        }

        return self._safety_report


    # --------------------------------------------------
    # 仿真与指标
    # --------------------------------------------------

    async def _simulate(self, stop_s: float,
                        persist: str | None = None,
                        reuse: bool = True) -> dict:
        """跑一次仿真并算指标。

        V8.1 两处改动（都是纠错，不是放松判据）：

        1. `evaluate(expected_end_s=stop_s)` —— 评价窗口用**本次实际跑的**
           窗口。旧代码固定传 full_stop_s，短窗口下会把「0.3 s 内还没稳」
           的候选判成「不在 1 s 窗口内稳定」，参考时间与证据不一致。
        2. 同一次整定内，参数 / 窗口 / MaxStep / 落盘模式完全相同的仿真
           直接复用结果：finalize 归一 best 时若 verify 已跑过同一组完整
           窗口，就不再重跑 17.5 s。缓存键含 persist，避免把「无文件」的
           结果当成「有归档证据」复用。
        """

        stop_s = float(stop_s)
        persist_key = "" if persist is None else str(persist)
        params = self.current
        cache_key = None

        if reuse and params is not None:
            cache_key = (params.key(), round(stop_s, 9),
                         None if self.s.max_step_s is None
                         else round(float(self.s.max_step_s), 12),
                         persist_key)

            cached = self._sim_cache.get(cache_key)

            if cached is not None:
                self._info("    仿真复用 run %s（%s 已在 %.3fs 窗口跑过，"
                           "persist=%s），不重跑"
                           % (cached["run_id"], params.describe(), stop_s,
                              persist_key or "默认"))

                return dict(cached, reused=True)

        started = time.perf_counter()
        result = await self._bridge.simulate(stop_time_s=stop_s,
                                            max_step_s=self.s.max_step_s,
                                            persist=persist)
        run = result["run"]
        elapsed = time.perf_counter() - started
        self._sim_time_s += elapsed
        self._sim_count += 1

        # V7.4：先用仿真数据里的通道语义核对 i/v/lv 通道，再算指标。
        # 语义缺失或有歧义时 resolve_channels 会退回 V3.3 硬编码，
        # 并把退回原因写进 notes —— 绝不会静默取错通道。
        channel_map, channel_notes = resolve_channels(run)
        self._channel_map = channel_map
        self._channel_notes = channel_notes
        self._log_channel_mapping()

        metrics = analyse(run, self.s.goals, channel_map)
        evaluation = evaluate(metrics, self.s.goals,
                              expected_end_s=stop_s)

        self._info("    仿真耗时 %.2f s（窗口 %.3fs，%d 点，来源 %s）"
                   % (elapsed, stop_s, metrics["samples"],
                      result.get("source") or "-"))

        sim = {"run_id": result["run_id"], "path": result["path"],
               "metrics": metrics, "evaluation": evaluation,
               "samples": metrics["samples"], "stop_s": stop_s,
               "eval_window_s": stop_s, "wall_s": round(elapsed, 3),
               "persist": persist_key or None, "reused": False,
               "source": result.get("source")}

        if cache_key is not None:
            self._sim_cache[cache_key] = sim

        return dict(sim)

    def _scoring_stop(self) -> float:
        """候选评分用的仿真时长（V8.0）。

        scoring_stop_s 未启用（<=0）或不短于完整时长时，返回 full_stop_s，
        也就是与 V7.x 完全相同的完整窗口。
        """

        full = float(self.s.full_stop_s)
        stop = float(self.s.scoring_stop_s or 0.0)

        if stop <= 0.0 or stop >= full:
            return full

        return stop

    def _candidate_persist(self) -> str:
        """候选轮落盘策略：短窗口评分时波形只留内存，完整窗口时保持旧行为。"""

        return "none" if self._scoring_stop() < float(self.s.full_stop_s) \
            else "full"

    def _scoring_window_text(self) -> str:
        """一句话说明候选评分窗口，供日志与 LLM 上下文使用。"""

        stop = self._scoring_stop()

        if stop >= float(self.s.full_stop_s):
            return "完整窗口 %.3fs" % stop

        return ("短窗口 %.3fs（仅作粗筛；结论由完整 %.3fs 窗口复核后给出）"
                % (stop, self.s.full_stop_s))

    def _log_channel_mapping(self) -> None:
        """通道映射说明只打印一次，避免每个候选轮次都刷同一段话。"""

        if self._channel_notes_logged or not self._channel_notes:
            return

        self._channel_notes_logged = True
        self._info("    通道语义：%s" % "；".join(self._channel_notes))

    def _channel_mapping_text(self) -> str:
        """一句话说明本次指标实际用了哪三个通道，以及语义是否被采纳。"""

        i_ch = self._channel_map.get("i_ch", I_CH)
        v_ch = self._channel_map.get("v_ch", V_CH)
        lv_ch = self._channel_map.get("lv_ch", LV_CH)

        text = ("指标通道：ch%d=电感电流 iL，ch%d=母线电压 VHV，ch%d=低压侧 Vl；"
                % (i_ch, v_ch, lv_ch))

        if self._channel_map:
            text += "通道已由仿真数据的通道语义（.plecs 证据链）核对。"
        else:
            text += "通道语义不可用，按 V3.3 硬编码读取。"

        if self._channel_notes:
            text += "（%s）" % "；".join(self._channel_notes)

        return text

    def _safety_gate(self, metrics: dict, evaluation: dict) -> tuple:
        """短时试运行的安全判定：只看“是否异常/是否失控”，不看是否达标。

        V4.1 修正：短窗口（20~100 ms）内母线往往还在启动瞬态，此时「末段低通
        峰峰值大」是瞬态而不是振荡。因此振荡判据只在「尾段均值已进入目标带」
        时生效；未被兜住的失稳仍由硬限（|iL|、母线电压、低压侧）拦截，
        安全边界没有放松。
        """

        goals = self.s.goals
        reasons = list(evaluation.get("aborts") or [])
        notes = []

        if metrics["i_abs_max"] > goals.i_abnormal_a:
            reasons.append("异常电流：|iL| 峰值 %.2f A > %.1f A"
                           % (metrics["i_abs_max"], goals.i_abnormal_a))

        osc = metrics.get("oscillation") or {}
        v_tail = metrics.get("V_tail_mean")

        if osc.get("oscillating"):
            near_setpoint = (v_tail is not None
                             and abs(v_tail - goals.v_ref)
                             <= goals.band * goals.v_ref)

            if near_setpoint:
                reasons.append(
                    "在目标带内持续振荡：末段低通 V_pp=%s V, i_pp=%s A, 符号翻转=%s"
                    % (_g(osc.get("v_lp_pp")), _g(osc.get("i_lp_pp")),
                       osc.get("v_sign_flips")))

            else:
                notes.append(
                    "末段低通波动 V_pp=%s V / i_pp=%s A，但母线尚在启动瞬态"
                    "（尾段均值 %s V 未进入 ±%.0f%% 带），不判为振荡；"
                    "仍按硬限（|iL|、母线电压、低压侧）判安全"
                    % (_g(osc.get("v_lp_pp")), _g(osc.get("i_lp_pp")),
                       _g(v_tail), goals.band * 100.0))

        return (not reasons), reasons, notes

    # --------------------------------------------------
    # 分阶段试运行
    # --------------------------------------------------

    async def staged_safety(self, params: ParamSet,
                            stages: tuple | None = None) -> dict:
        """按阶段延长仿真时长；任一阶段异常立即停止。"""

        stages = stages or self.s.safety_stages
        outcomes: list = []
        passed = True
        reasons: list = []

        for stop in stages:
            self.safety_sims += 1
            sim = await self._simulate(stop)
            passed, reasons, notes = self._safety_gate(sim["metrics"],
                                                       sim["evaluation"])

            self._info("    试运行 %.3fs → run %s：|iL|峰值=%.3f A，"
                       "VHV max=%.3f V，min=%.3f V，尾段均值=%.3f V，%s"
                       % (stop, sim["run_id"], sim["metrics"]["i_abs_max"],
                          sim["metrics"]["V_full_max_raw"],
                          sim["metrics"]["V_full_min_raw"],
                          sim["metrics"]["V_tail_mean"],
                          "通过" if passed else "异常：" + "；".join(reasons)))

            for note in notes:
                self._info("      [说明] " + note)

            for note in (sim["evaluation"].get("notes") or []):
                self._info("      [说明] " + note)

            self._save_record("safety", params, params, sim, {
                "agent_analysis": "分阶段试运行（%.3f s）：安全检查%s"
                                  % (stop, "通过" if passed else "未通过"),
                "note": ("" if passed else "；".join(reasons)),
                "safety_notes": notes,
            })
            outcomes.append({"stop_s": stop, "run_id": sim["run_id"],
                             "passed": passed, "reasons": reasons,
                             "notes": notes,
                             "i_abs_max": sim["metrics"]["i_abs_max"],
                             "v_max": sim["metrics"]["V_full_max_raw"],
                             "v_min": sim["metrics"]["V_full_min_raw"],
                             "v_tail_mean": sim["metrics"]["V_tail_mean"]})

            if not passed:
                break

        return {"ok": passed, "outcomes": outcomes, "reasons": reasons,
                "last": outcomes[-1] if outcomes else None}


    # --------------------------------------------------
    # 参数写入 + 记录
    # --------------------------------------------------

    async def _apply_params(self, params: ParamSet) -> dict:
        before = await self._read_params()
        outcome_v = await self._bridge.write_pi(self.s.ctrl_voltage,
                                               params.v_kp, params.v_ki, 0.0)
        outcome_i = await self._bridge.write_pi(self.s.ctrl_current,
                                               params.i_kp, params.i_ki, 0.0)
        after = await self._read_params()
        verified = bool(outcome_v["verified"] and outcome_i["verified"]
                        and _params_close(after, params))

        self._info("    写入 %s → 回读 %s（%s）"
                   % (params.describe(), after.describe(),
                      "一致" if verified else "不一致"))

        if not verified:
            raise TunerError("参数回读与写入不一致：期望 %s，实际 %s"
                             % (params.describe(), after.describe()))

        self.current = after

        return {"before": before, "after": after, "verified": verified}

    def _save_record(self, kind: str, params_before: ParamSet,
                     params_after: ParamSet, sim: dict | None,
                     extra: dict) -> dict:

        metrics = (sim or {}).get("metrics") or {}
        evaluation = (sim or {}).get("evaluation") or {}

        record = {
            "task_id": self.s.task_id,
            "round_index": len(self.records),
            "kind": kind,
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "params_before": params_before.as_dict(),
            "params_after": params_after.as_dict(),
            "params_change": diff_text(params_after, params_before),
            "run_id": (sim or {}).get("run_id"),
            "run_path": (sim or {}).get("path"),
            "sim_stop_s": (sim or {}).get("stop_s"),
            "samples": (sim or {}).get("samples"),
            "feasible": evaluation.get("feasible"),
            "violations": evaluation.get("violations") or [],
            "aborts": evaluation.get("aborts") or [],
            "objectives": evaluation.get("objectives") or {},
            "metrics": metrics,
            "rank_key": evaluation.get("rank_key"),
            "eval_window_s": (sim or {}).get("eval_window_s"),
            "is_best": False,
            "decision_source": extra.pop("decision_source", "agent"),
            "agent_analysis": extra.pop("agent_analysis", ""),
            "agent_strategy": extra.pop("agent_strategy", ""),
            "agent_expected": extra.pop("agent_expected", ""),
            "agent_confidence": extra.pop("agent_confidence", None),
            "numeric_hint": extra.pop("numeric_hint", ""),
            "guard_note": extra.pop("guard_note", ""),
            "note": extra.pop("note", ""),
        }
        record.update(extra)

        path = self._store.save_round(record)
        self.records.append(record)
        self._info("    [记录] %s → %s" % (kind, path.name))

        return record


    # --------------------------------------------------
    # 决策上下文（喂给 LLM 的真实数据）
    # --------------------------------------------------

    def _history_rows(self) -> list:
        rows = []

        for record in self.records:

            if record["kind"] in ("safety", "theory"):
                continue

            metrics = record.get("metrics") or {}
            obj = record.get("objectives") or {}
            settle = obj.get("settle_s")
            osc = metrics.get("oscillation") or {}

            rows.append({
                "round": record["round_index"],
                "kind": record["kind"],
                "voltage_kp": record["params_after"]["voltage"]["kp"],
                "voltage_ki": record["params_after"]["voltage"]["ki"],
                "current_kp": record["params_after"]["current"]["kp"],
                "current_ki": record["params_after"]["current"]["ki"],
                "i_peak_a": _r(obj.get("i_peak_a")),
                "settle_ms": None if settle is None else _r(settle * 1000.0),
                "rise_ms": None if obj.get("rise_s") is None
                           else _r(obj["rise_s"] * 1000.0),
                "overshoot_pct": _r(obj.get("overshoot_pct")),
                "ss_err_pct": _r(obj.get("ss_err_pct"), 5),
                "v_mean": _r(metrics.get("V_tail_mean"), 5),
                "v_ripple_20k": _r(metrics.get("V_ripple_20k_mean"), 5),
                "i_tail_mean": _r(metrics.get("i_tail_mean"), 5),
                "ch2_mean": _r((metrics.get("ch2") or {}).get("tail_mean"), 5),
                "oscillating": osc.get("oscillating"),
                "feasible": record.get("feasible"),
                "violations": record.get("violations"),
                "aborts": record.get("aborts"),
            })

        return rows

    def _bounds(self) -> dict:
        cur = self.current or self.s.initial
        low = ParamSet(*(x * 0.1 for x in cur.as_vector()))
        high = ParamSet(*(x * 5.0 for x in cur.as_vector()))

        return {
            "rule": "每个 Kp/Ki 必须落在当前值的 0.1~5 倍之间"
                    "（软件边界，不是推荐值）",
            "voltage": {"kp": [low.v_kp, high.v_kp],
                        "ki": [low.v_ki, high.v_ki]},
            "current": {"kp": [low.i_kp, high.i_kp],
                        "ki": [low.i_ki, high.i_ki]},
        }

    def _decision_context(self, mode: str,
                          extra: dict | None = None) -> dict:
        best = None

        if self.best:
            best = {
                "round": self.best["record"]["round_index"],
                "params": self.best["params"].as_dict(),
                "objectives": self.best["record"].get("objectives"),
            }

        context = {
            "mode": mode,
            "goals": {
                "v_ref": self.s.goals.v_ref,
                "overshoot_pct_max": self.s.goals.overshoot_pct_max,
                "ss_err_pct_max": self.s.goals.ss_err_pct_max,
                "band_pct": self.s.goals.band * 100,
                "settle_max_ms": (None if self.s.goals.settle_max_s is None
                                  else self.s.goals.settle_max_s * 1000.0),
                "i_peak_max_a": self.s.goals.i_peak_max_a,
                "priorities": ["不振荡/不失控/无异常电流/满足超调与稳态误差",
                               "调节时间尽可能短",
                               "启动电流峰值尽量低、稳态纹波尽量小"],
                "budget": {"candidates_used": self.candidate_sims,
                           "candidates_max": self.s.max_candidates},
            },
            "current_params": (self.current or self.s.initial).as_dict(),
            "bounds": self._bounds(),
            "history": self._history_rows(),
            "tried_params": [p.as_dict() for p in self.tried],
            "best": best,
            "numeric_hint": self._numeric_hint(),
            "measured_facts": {
                "channels": "ch0=iL(A), ch1=VHV(V), ch2=低压侧Vl(V)",
                "pwm": self._safety_report.get("pwm"),
                "pi_limits": {
                    "voltage": self._safety_report.get("pi_voltage"),
                    "current": self._safety_report.get("pi_current"),
                },
                "note": "低通=1 个开关周期(50us)时间加权均值；超调与振荡按低通判定",
                # V8.0：候选轮的实际评分窗口。短窗口时「调节时间」只代表这段时间，
                # 不能说成完整 x s 的结论；完整窗口下这句就写明是完整窗口。
                "scoring_window": self._scoring_window_text(),
            },
        }

        if extra:
            context.update(extra)

        if self.theory:
            context["theory"] = {
                "params": self.theory.get("design_params"),
                "crossover_hz": self.theory.get("crossover_hz"),
                "plant": self.theory.get("plant"),
                "drive_voltage_v": self.theory.get("drive_voltage_v"),
                "topology": self.theory.get("topology"),
                "circuit_sources": (self.theory.get("circuit") or {}).get("sources"),
                "derived": self.theory.get("derived"),
                "apply_conditions": self.theory.get("apply_conditions"),
                "units": self.theory.get("units"),
                "alternate_plant": self.theory.get("alternate"),
                "note": "当前基准轮的参数就是这组理论公式值；请基于真实仿真表现"
                        "继续改进，不要重复公式计算",
            }

            context["formulas"] = {
                "current": (self.theory.get("formulas") or {}).get("current"),
                "voltage": (self.theory.get("formulas") or {}).get("voltage"),
                "source": "agent/optimizer/pi_calculator.py（代码计算，不是 LLM 心算）",
            }

        context["knowledge"] = knowledge.prompt_block(
            tags=knowledge.PRESETS["tuning"])
        context["prior_experiments"] = self._memory.prior_context(
            self.s.model_name)

        return context

    def _numeric_hint(self) -> dict | None:
        hint = self._advisor.suggest(self.current or self.s.initial)

        if not hint:
            return None

        return {
            "params": hint["params"].as_dict(),
            "ratio_to_current": hint["ratio_to_reference"],
            "r2": _r(hint["r2"]),
            "n_points": hint["n_points"],
            "text": hint["text"],
        }

    async def _ask_llm(self, context: dict,
                       feedback: str | None = None) -> dict | None:
        payload = json.dumps(context, ensure_ascii=False, indent=1)

        if feedback:
            payload += ("\n\n上一次输出被拒绝，原因：%s\n请修正后重新只输出 JSON。"
                        % feedback)

        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": payload},
        ]

        for attempt in range(self.s.llm_retries + 1):
            try:
                message = await asyncio.to_thread(self._llm.chat, messages)

            except LLMError as exc:
                self._info("    [LLM 失败] %s（第 %d 次）" % (exc, attempt + 1))

                if attempt >= self.s.llm_retries:
                    return None

                continue

            text = (message.get("content") or "").strip()
            data = _extract_json(text)

            if data is None:
                self._info("    [LLM 输出非 JSON] %r" % text[:200])
                messages.append({"role": "assistant", "content": text})
                messages.append({"role": "user",
                                 "content": "只能输出一个 JSON 对象，请重来。"})
                continue

            return data

        return None


    # --------------------------------------------------
    # 决策：LLM 提案 → 约束检查 → 反馈重试 → 数值回退
    # --------------------------------------------------

    async def _decide_next(self, mode: str = "tune",
                           extra: dict | None = None) -> dict:
        context = self._decision_context(mode, extra)
        feedback = None
        guard_notes: list = []

        for attempt in range(3):
            data = await self._ask_llm(context, feedback)

            if data is None:
                self.llm_failures += 1
                self._info("    LLM 未返回可用 JSON，改用数值回退建议")
                break

            if data.get("stop") is True:
                return {"stop": True, "agent": data,
                        "reason": data.get("analysis") or "Agent 请求停止"}

            try:
                proposed = parse_params({
                    "voltage": data.get("voltage") or {},
                    "current": data.get("current") or {},
                })

            except GuardError as exc:
                feedback = "参数不合法：%s" % exc
                self._info("    [约束] " + feedback)
                continue

            reference = self.current or self.s.initial
            issues = bound_violations(proposed, reference)

            if issues:
                if attempt < 1:
                    feedback = ("参数越界：%s。必须在给定边界内重新给出，"
                                "不要越界。" % "；".join(issues))
                    self._info("    [约束] " + feedback)
                    continue

                proposed, clipped = clamp_to_bounds(proposed, reference)
                guard_notes.append("越界已裁剪：" + "；".join(clipped))
                self._info("    [约束] " + guard_notes[-1])

            if is_duplicate(proposed, self.tried):
                if attempt < 2:
                    feedback = "该参数组合与已完成的实验重复，请给出不同的组合。"
                    self._info("    [约束] " + feedback)
                    continue

                fallback = self._fallback_params()

                if fallback is None:
                    return {"stop": True, "agent": data,
                            "reason": "无法构造新的未试参数组合（搜索已收敛）"}

                guard_notes.append("重复实验被拦截，改用数值回退建议")
                proposed = fallback

            return {"stop": False, "params": proposed, "agent": data,
                    "guard": "；".join(guard_notes) or "全部通过",
                    "source": "agent"}

        fallback = self._fallback_params()

        if fallback is None:
            return {"stop": True, "agent": {},
                    "reason": "LLM 与数值回退都无法给出新的未试参数"}

        return {"stop": False, "params": fallback, "agent": {},
                "guard": "LLM 未给出可用参数，使用数值回退建议",
                "source": "numeric_fallback"}

    def _fallback_params(self) -> ParamSet | None:
        """数据驱动回退：沿数值梯度方向继续走，直到得到未试过的组合。"""

        base = self.current or self.s.initial
        hint = self._advisor.suggest(base)

        if hint is None:
            return None

        target = hint["params"].as_vector()
        cur = base.as_vector()
        ratios = [t / c for t, c in zip(target, cur)]

        for k in range(1, 6):
            vec = [c * (r ** (1 + k)) for c, r in zip(cur, ratios)]
            candidate = ParamSet(*vec)
            candidate, _ = clamp_to_bounds(candidate, base)

            if candidate.key() != base.key() and \
                    not is_duplicate(candidate, self.tried):
                return candidate

        return None


    # --------------------------------------------------
    # 步骤 4 + 基准仿真
    # --------------------------------------------------

    async def run_baseline(self) -> None:
        label = self._init_label()

        self._rule("[4] %s 分阶段试运行（%s）"
                   % (label, " → ".join("%.3gs" % x
                                        for x in self.s.safety_stages)))

        params = self.current
        self.tried.append(params)
        staging = await self.staged_safety(params)

        if not staging["ok"]:
            last = staging["last"] or {}
            self._info("  %s 未通过安全检查：%s"
                       % (label, "；".join(staging["reasons"])))
            self.baseline_ok = False
            self.consecutive_aborts += 1
            self._save_record("baseline", params, params, None, {
                "agent_analysis": ("%s 在 %.3f s 阶段即出现异常：%s"
                                   % (label, last.get("stop_s", 0.0),
                                      "；".join(staging["reasons"]))),
                "note": "%s 被判不安全，未执行完整 %.3f s 基准仿真"
                        % (label, self.s.full_stop_s),
            })
            return

        baseline_stop = self._scoring_stop()

        if baseline_stop < float(self.s.full_stop_s):
            self._info("  分阶段试运行全部通过，执行基准仿真 %.3fs"
                       "（短窗口口径，与候选一致；完整口径由复核与 finalize 给出）"
                       % baseline_stop)
        else:
            self._info("  分阶段试运行全部通过，执行完整 %.3f s 基准仿真"
                       % baseline_stop)

        sim = await self._simulate(baseline_stop, persist="full")
        self._log_sim(sim, "基准")
        mcp = await self._mcp_analysis()

        record = self._save_record("baseline", params, params, sim, {
            "agent_analysis": "%s 的完整基准表现" % label,
            "note": "基准仿真不计入候选次数",
            "mcp_analyze": mcp,
        })
        self._advisor.add(params, sim["evaluation"], "baseline")
        self._update_best(record, params, sim["evaluation"])
        self.baseline_ok = True

    # --------------------------------------------------
    # 最优跟踪 / 回退 / 日志
    # --------------------------------------------------

    def _update_best(self, record: dict, params: ParamSet,
                     evaluation: dict) -> bool:

        if self.best is not None and not is_better(
                evaluation["rank_key"], self.best["evaluation"]["rank_key"]):
            return False

        if self.best is not None:
            previous = self.best["record"]
            previous["is_best"] = False
            self._store.save_round(previous)

        record["is_best"] = True
        self._store.save_round(record)
        self.best = {"params": params, "evaluation": evaluation,
                     "record": record, "run_id": record.get("run_id")}

        self._info("    → 新的历史最优：%s（rank=%s）"
                   % (params.describe(), evaluation["rank_key"]))

        return True

    async def _rollback(self) -> None:
        if self.best is None:
            return

        target = self.best["params"]

        if self.current is not None and self.current.key() == target.key():
            return

        await self._apply_params(target)
        self._info("    已回退到历史最优：%s" % target.describe())

    def _log_sim(self, sim: dict, tag: str) -> None:
        metrics = sim["metrics"]
        evaluation = sim["evaluation"]
        obj = evaluation["objectives"]
        settle = obj["settle_s"]

        self._info(
            "    [%s] run %s：|iL|峰值=%.3f A，调节时间=%s ms，超调=%.4f%%，"
            "稳态误差=%.5f%%，V纹波(20k)=%.4f V，可行=%s"
            % (tag, sim["run_id"], metrics["i_abs_max"],
               "-" if settle is None else "%.3f" % (settle * 1000.0),
               metrics["V_overshoot_filt_pct"], metrics["V_tail_error_pct"],
               metrics["V_ripple_20k_mean"] or 0.0,
               "是" if evaluation["feasible"] else "否"))

        for item in evaluation["violations"]:
            self._info("      违反：" + item)
        for item in evaluation["aborts"]:
            self._info("      中止：" + item)

    async def _mcp_analysis(self) -> dict:
        """用 MCP analyze_waveform 对三通道各做一次独立分析（交叉校验）。

        V7.4：通道索引取自本次会话实测的通道映射（self._channel_map），
        语义不可用时退回 V3.3 的 0/1/2。
        """

        out = {}

        i_ch = self._channel_map.get("i_ch", I_CH)
        v_ch = self._channel_map.get("v_ch", V_CH)
        lv_ch = self._channel_map.get("lv_ch", LV_CH)

        for channel, name in ((i_ch, "iL_ch%d" % i_ch),
                              (v_ch, "VHV_ch%d" % v_ch),
                              (lv_ch, "Vl_ch%d" % lv_ch)):
            try:
                result = await self._bridge.analyze(channel, 0.002)
                out[name] = result["text"][:1500]

            except BridgeError as exc:
                out[name] = "analyze_waveform 失败：%s" % exc

        return out


    # --------------------------------------------------
    # 步骤 5：自主整定主循环
    # --------------------------------------------------

    async def tune(self) -> None:
        self._rule("[5] 自主整定主循环（候选上限 %d 次）"
                   % self.s.max_candidates)

        while True:
            if self.candidate_sims >= self.s.max_candidates:
                self.stop_reason = ("达到候选仿真上限 %d 次"
                                    % self.s.max_candidates)
                break

            if self.llm_failures >= self.s.max_llm_failures:
                self.stop_reason = ("LLM 连续 %d 次未给出可用决策"
                                    % self.llm_failures)
                break

            mode = "tune" if self.baseline_ok else "safety"
            extra = None

            if mode == "safety":
                failed = [r for r in self.records
                          if r["kind"] == "safety" and r.get("note")]

                # V8.1：预检查合并进评分窗口后，异常候选记的是
                # candidate_aborted 而不是 safety，这里兜底取它，
                # 否则 LLM 会拿到空的故障详情。
                if not failed:
                    failed = [r for r in self.records
                              if r["kind"] == "candidate_aborted"
                              and r.get("note")]
                extra = {
                    "fault": "当前参数在短时试运行中出现异常，必须先给出更保守、"
                             "能安全运行的参数，而不是在异常参数上微调。",
                    "fault_details": failed[-1]["note"] if failed else "",
                    "fault_metrics": ({
                        "i_abs_max": failed[-1]["metrics"].get("i_abs_max"),
                        "v_max": failed[-1]["metrics"].get("V_full_max_raw"),
                        "v_min": failed[-1]["metrics"].get("V_full_min_raw"),
                    } if failed and failed[-1].get("metrics") else {}),
                }

            self._info("")
            self._info("  第 %d 轮候选决策（mode=%s）"
                       % (self.candidate_sims + 1, mode))
            decision = await self._decide_next(mode, extra)

            if decision["stop"]:
                self.stop_reason = ("Agent 主动停止：%s"
                                    % (decision.get("reason") or "无说明"))
                break

            params = decision["params"]
            agent = decision.get("agent") or {}

            if is_duplicate(params, self.tried):
                self.stop_reason = "无法得到未试过的新参数组合"
                break

            self._info("    Agent 提案（来源=%s）：%s"
                       % (decision.get("source"), params.describe()))

            for key, label in (("analysis", "分析"), ("strategy", "策略"),
                               ("expected_effect", "预期")):
                if agent.get(key):
                    self._info("      %s：%s" % (label, agent[key]))

            if decision.get("guard"):
                self._info("      约束：%s" % decision["guard"])

            hint_text = ((self._numeric_hint() or {}).get("text", ""))

            applied = await self._apply_params(params)
            self.tried.append(params)
            self.candidate_sims += 1

            # V8.1：短窗口评分时，0.05 s 预检查被评分窗口完全覆盖（同一套
            # 安全判据、更长的证据），单独再跑一次纯属浪费（实测 0.93 s/轮）。
            # 合并后仍在评分结果上跑 _safety_gate，判定边界没放松。
            merge_precheck = (self._scoring_stop()
                              > float(self.s.precheck_stop_s))

            if merge_precheck:
                pre = {"ok": True, "outcomes": [], "reasons": [],
                       "last": None, "merged": True}

            else:
                pre = await self.staged_safety(
                    params, stages=(self.s.precheck_stop_s,))

            if not pre["ok"]:
                self._save_record("candidate_aborted", applied["before"],
                                  applied["after"], None, {
                    "decision_source": decision.get("source", "agent"),
                    "agent_analysis": agent.get("analysis", ""),
                    "agent_strategy": agent.get("strategy", ""),
                    "agent_expected": agent.get("expected_effect", ""),
                    "agent_confidence": agent.get("confidence"),
                    "numeric_hint": hint_text,
                    "guard_note": decision.get("guard", ""),
                    "note": "短时预检查未通过：" + "；".join(pre["reasons"]),
                })
                self.consecutive_aborts += 1
                self.no_improve += 1
                self._info("    预检查未通过 → 回退历史最优")
                await self._rollback()

                if self.consecutive_aborts >= self.s.max_consecutive_aborts:
                    self.stop_reason = ("连续 %d 次候选出现异常，触发安全停止"
                                        % self.consecutive_aborts)
                    break

                continue

            self.consecutive_aborts = 0
            sim = await self._simulate(self._scoring_stop(),
                                       persist=self._candidate_persist())
            self._log_sim(sim, "第 %d 轮" % self.candidate_sims)

            if merge_precheck:
                # 预检查已合并：用评分窗口的实际结果补一次安全检查。
                # 判据与 staged_safety 完全同一套（_safety_gate），
                # 只是证据窗口更长，所以边界只会更清楚、不会更松。
                gate_ok, gate_reasons, gate_notes = self._safety_gate(
                    sim["metrics"], sim["evaluation"])

                for note in gate_notes:
                    self._info("      [说明] " + note)

                if not gate_ok:
                    self._save_record("candidate_aborted", applied["before"],
                                      applied["after"], sim, {
                        "decision_source": decision.get("source", "agent"),
                        "agent_analysis": agent.get("analysis", ""),
                        "agent_strategy": agent.get("strategy", ""),
                        "agent_expected": agent.get("expected_effect", ""),
                        "agent_confidence": agent.get("confidence"),
                        "numeric_hint": hint_text,
                        "guard_note": decision.get("guard", ""),
                        "merged_precheck": True,
                        "note": "评分窗口安全检查未通过（预检查已合并）："
                                + "；".join(gate_reasons),
                    })
                    self.consecutive_aborts += 1
                    self.no_improve += 1
                    self._info("    评分窗口安全检查未通过 → 回退历史最优")
                    await self._rollback()

                    if self.consecutive_aborts >= self.s.max_consecutive_aborts:
                        self.stop_reason = ("连续 %d 次候选出现异常，触发安全停止"
                                            % self.consecutive_aborts)
                        break

                    continue

            mcp = await self._mcp_analysis()

            record = self._save_record("candidate", applied["before"],
                                       applied["after"], sim, {
                "decision_source": decision.get("source", "agent"),
                "agent_analysis": agent.get("analysis", ""),
                "agent_strategy": agent.get("strategy", ""),
                "agent_expected": agent.get("expected_effect", ""),
                "agent_confidence": agent.get("confidence"),
                "numeric_hint": hint_text,
                "guard_note": decision.get("guard", ""),
                "mcp_analyze": mcp,
            })
            self._advisor.add(params, sim["evaluation"], "candidate")

            improved = self._update_best(record, params, sim["evaluation"])

            if improved:
                self.no_improve = 0
            else:
                self.no_improve += 1
                self._info("    本轮未优于历史最优 → 回退")
                await self._rollback()

            evaluation = sim["evaluation"]

            if evaluation["feasible"] and \
                    self.candidate_sims >= self.s.min_rounds:
                self.stop_reason = ("第 %d 轮候选已满足全部控制目标"
                                    % self.candidate_sims)
                break

            if self.no_improve >= self.s.max_no_improve:
                self.stop_reason = ("连续 %d 轮未取得有效改善，停止探索"
                                    % self.no_improve)
                break


    # --------------------------------------------------
    # 步骤 5b：短窗口粗筛 → 完整窗口复核
    # --------------------------------------------------

    async def verify_shortlist(self) -> dict:
        """对短窗口排名前 N 名各跑一次完整窗口，用完整窗口的评价重排。

        为什么必须做：短窗口只能当粗筛。metrics.evaluate 的「窗口内是否稳定」
        判据对短窗口更严，可能把「0.5 s 才稳」的候选误判为未稳而淘汰；方向
        保守（不会把坏的说成好的），但**排序**可能与完整窗口不一致。所以
        最终排序必须由完整窗口决定，不能由短窗口决定。

        第 1 名与 finalize 的完整复现参数相同，会因为 _simulate 的仿真缓存
        而不再重跑；实际额外开销是 (N-1) 次完整仿真。
        """

        full = float(self.s.full_stop_s)
        short = self._scoring_stop()
        k = int(self.s.verify_top_k or 0)

        if k <= 0:
            return {"skipped": True,
                    "reason": "verify_top_k=0（按参数关闭完整窗口复核）"}

        if short >= full:
            return {"skipped": True,
                    "reason": "候选本来就跑在完整 %.3fs 窗口上，无需复核" % full}

        ranked = sorted(
            [r for r in self.records
             if r["kind"] == "candidate" and r.get("run_id")],
            key=lambda r: tuple(r.get("rank_key") or (2, 0.0, 0.0, 0.0)))

        picked: list = []
        seen: set = set()

        for record in ranked:
            params = _params_from_dict(record.get("params_after") or {})

            if params is None or params.key() in seen:
                continue

            seen.add(params.key())
            picked.append((record, params))

            if len(picked) >= k:
                break

        if not picked:
            return {"skipped": True, "reason": "没有可复核的候选记录"}

        self._rule("[5b] 短窗口粗筛 → 完整 %.3fs 窗口复核前 %d 名"
                   % (full, len(picked)))

        rechecked: list = []

        for index, (record, params) in enumerate(picked, start=1):
            if self.current is None or self.current.key() != params.key():
                await self._apply_params(params)

            self._info("  复核 %d/%d：%s（短窗口 rank=%s）"
                       % (index, len(picked), params.describe(),
                          record.get("rank_key")))

            sim = await self._simulate(full, persist="full")
            self._log_sim(sim, "复核%d" % index)

            # 复用缓存时 latest 波形不一定属于这组参数，不做 MCP 分析
            mcp = None if sim.get("reused") else await self._mcp_analysis()

            new_record = self._save_record("verify", params, params, sim, {
                "decision_source": "shortlist_verify",
                "agent_analysis": ("短窗口粗筛排名第 %d 名，用完整 %.3fs 窗口复核"
                                   % (index, full)),
                "note": ("短窗口 rank=%s → 完整窗口 rank=%s，可行=%s"
                         % (record.get("rank_key"),
                            sim["evaluation"]["rank_key"],
                            "是" if sim["evaluation"]["feasible"] else "否")),
                "short_rank": index,
                "short_rank_key": record.get("rank_key"),
                "short_run_id": record.get("run_id"),
                "mcp_analyze": mcp,
            })

            became_best = self._update_best(new_record, params,
                                            sim["evaluation"])

            rechecked.append({
                "short_rank": index,
                "params": params.as_dict(),
                "short_rank_key": record.get("rank_key"),
                "full_rank_key": sim["evaluation"]["rank_key"],
                "full_feasible": sim["evaluation"]["feasible"],
                "became_best": became_best,
                "run_id": sim["run_id"],
                "reused": sim.get("reused"),
            })

        # 复核完把内存参数归位到历史最优：这样 finalize 的完整复现能命中
        # 复核缓存（同参数 + 同窗口 + persist=full），不必再跑一次完整仿真。
        if self.best is not None and (self.current is None
                                      or self.current.key()
                                      != self.best["params"].key()):
            await self._apply_params(self.best["params"])

        changed = any(item["became_best"] for item in rechecked[1:])
        winner = next((item["short_rank"] for item in rechecked
                       if item["became_best"]), None)

        report = {
            "skipped": False,
            "short_window_s": short,
            "full_window_s": full,
            "rechecked": rechecked,
            "changed_best": changed,
            "note": ("短窗口排序与完整窗口一致（复核未改变历史最优）"
                     if not changed else
                     "短窗口排序与完整窗口**不一致**：完整窗口把短窗口第 %s 名"
                     "排得更优，已按完整窗口结论更新历史最优" % winner),
        }

        self._info("  %s" % report["note"])

        return report

    # --------------------------------------------------
    # 步骤 6：最终复现 + 汇总
    # --------------------------------------------------

    async def finalize(self) -> dict:
        self._rule("[6] 收尾：写入历史最优参数 → 回读 → 完整复现")

        params = (self.best["params"] if self.best
                  else (self.current or self.s.initial))

        applied = await self._apply_params(params)
        self._info("  最终参数（回读确认）：%s" % applied["after"].describe())

        sim = await self._simulate(self.s.full_stop_s, persist="full")
        self._log_sim(sim, "最终复现")

        # 复用复核阶段的仿真时，上游 latest 波形属于最后一次真跑的仿真，
        # 未必是这组参数 —— 此时不做 MCP 波形分析，避免把别的波形当成
        # 最终结果的佐证（宁缺勿错）。
        reused = bool(sim.get("reused"))
        mcp = None if reused else await self._mcp_analysis()
        reused_note = ("（复用复核阶段同参数、同窗口的仿真，未重跑；"
                       "该次波形分析见复核记录的 mcp_analyze）"
                       if reused else "")

        record = self._save_record("final_repro", applied["before"],
                                   applied["after"], sim, {
            "decision_source": "finalize",
            "agent_analysis": ("用历史最优参数重跑完整 %.3f s 仿真做复现验证%s"
                               % (float(self.s.full_stop_s), reused_note)),
            "note": "复现不计入候选次数" + reused_note,
            "mcp_analyze": mcp,
        })

        return {"record": record, "sim": sim, "applied": applied,
                "consistency": self._consistency(self.best, sim)}

    @staticmethod
    def _consistency(best: dict | None, sim: dict) -> dict:
        """把最终复现与历史最优轮的关键指标做对比。"""

        if not best:
            return {"available": False}

        old = (best["record"].get("objectives") or {})
        new = (sim["evaluation"].get("objectives") or {})
        deltas = {}

        for key in ("settle_s", "i_peak_a", "overshoot_pct", "ss_err_pct"):
            a, b = old.get(key), new.get(key)

            if a is None or b is None:
                deltas[key] = None
                continue

            deltas[key] = abs(float(b) - float(a))

        return {
            "available": True,
            "best_round": best["record"]["round_index"],
            "best_run_id": best["record"].get("run_id"),
            "final_run_id": sim["run_id"],
            "best_objectives": old,
            "final_objectives": new,
            "abs_delta": deltas,
            "identical": all(v is not None and v < 1e-9
                             for v in deltas.values()),
        }

    def _build_summary(self, final: dict, stop_reason: str) -> dict:
        metrics = final["sim"]["metrics"]
        evaluation = final["sim"]["evaluation"]
        obj = evaluation["objectives"]
        osc = metrics.get("oscillation") or {}
        goals = self.s.goals

        checks = {
            "voltage": abs(metrics["V_tail_error_pct"]) <= goals.ss_err_pct_max,
            "overshoot": (obj.get("overshoot_pct") is not None
                          and obj["overshoot_pct"] <= goals.overshoot_pct_max),
            "ss_error": abs(metrics["V_tail_error_pct"]) <= goals.ss_err_pct_max,
            "no_oscillation": not osc.get("oscillating"),
            "current": metrics["i_abs_max"] <= goals.i_abnormal_a,
            "low_side": not any("低压侧" in a for a in evaluation["aborts"]),
        }

        rows = []

        for record in self.records:
            m = record.get("metrics") or {}
            o = record.get("objectives") or {}
            violations = record.get("violations") or []
            note = record.get("note") or ""

            if not note and violations:
                note = violations[0]

            rows.append({
                "round_index": record["round_index"],
                "kind": record["kind"],
                "v_kp": record["params_after"]["voltage"]["kp"],
                "v_ki": record["params_after"]["voltage"]["ki"],
                "i_kp": record["params_after"]["current"]["kp"],
                "i_ki": record["params_after"]["current"]["ki"],
                "i_peak_a": o.get("i_peak_a"),
                "settle_s": o.get("settle_s"),
                "overshoot_pct": o.get("overshoot_pct"),
                "ss_err_pct": o.get("ss_err_pct"),
                "v_mean": m.get("V_tail_mean"),
                "feasible": record.get("feasible"),
                "is_best": record.get("is_best"),
                "run_id": record.get("run_id"),
                "note": note,
                "agent_analysis": record.get("agent_analysis"),
                "agent_strategy": record.get("agent_strategy"),
                "numeric_hint": record.get("numeric_hint"),
                "guard_note": record.get("guard_note"),
            })

        verdict = ("通过：全部控制目标满足" if evaluation["feasible"]
                   else "未完全达标：" + "；".join(evaluation["violations"]
                                                or evaluation["aborts"]
                                                or ["未知"]))

        return {
            "task_id": self.s.task_id,
            "model_name": self.s.model_name,
            "model_file": self.s.model_file,
            "started_at": self._started_at,
            "finished_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "model_params": self._model_params,
            "initial_params": self.s.initial.as_dict(),
            "initial_params_text": self.s.initial.describe(),
            "initial_source": self._init_label(),
            "theory": self.theory,
            "topology": ((self.theory or {}).get("topology")
                         or ((self.theory or {}).get("circuit") or {})
                         .get("topology")),
            "theory_plant": (self.theory or {}).get("plant"),
            "goal_text": self.s.goal_text,
            "pre_state": self._pre_state,
            "final_params": final["applied"]["after"].as_dict(),
            "final_params_text": final["applied"]["after"].describe(),
            "verdict": verdict,
            "stop_reason": stop_reason,
            "candidate_sims": self.candidate_sims,
            "safety_sims": self.safety_sims,
            "max_candidates": self.s.max_candidates,
            "goals": {
                "v_ref": goals.v_ref,
                "band": goals.band,
                "overshoot_pct_max": goals.overshoot_pct_max,
                "ss_err_pct_max": goals.ss_err_pct_max,
                "i_abnormal_a": goals.i_abnormal_a,
                "settle_max_s": goals.settle_max_s,
                "i_peak_max_a": goals.i_peak_max_a,
            },
            "safety_report": self._safety_report,
            "channel_map": dict(self._channel_map),
            "channel_notes": list(self._channel_notes),
            "final_metrics": metrics,
            "final_objectives": obj,
            "final_checks": checks,
            "final_consistent": final["consistency"],
            "warm_start": (self._warm_start_report or None),
            "shortlist_verify": (self._verify_report or None),
            "timing": {
                "wall_seconds": round(time.perf_counter() - self._wall_start, 2),
                "sim_seconds": round(self._sim_time_s, 2),
                "sim_count": self._sim_count,
                "scoring_stop_s": self._scoring_stop(),
                "full_stop_s": self.s.full_stop_s,
                "verify_top_k": self.s.verify_top_k,
                "precheck_stop_s": self.s.precheck_stop_s,
                "precheck_merged": (self._scoring_stop()
                                    > float(self.s.precheck_stop_s)),
                "candidate_sims": self.candidate_sims,
                "safety_sims": self.safety_sims,
                "verify_sims": len((self._verify_report or {}).get("rechecked")
                                   or []),
            },
            "rounds": rows,
            "conclusions": self._conclusions(final, checks),
        }


    def _conclusions(self, final: dict, checks: dict) -> list:
        metrics = final["sim"]["metrics"]
        obj = final["sim"]["evaluation"]["objectives"]
        items = [
            self._initial_conclusion(),
            "候选仿真 %d 次（上限 %d），短时安全试运行 %d 次。"
            % (self.candidate_sims, self.s.max_candidates, self.safety_sims),
            "最终参数：%s。" % final["applied"]["after"].describe(),
        ]

        if obj.get("settle_s") is not None:
            items.append(
                "最终指标：调节时间 %.3f ms，低频超调 %.4f%%，稳态均值 %.5f V"
                "（误差 %.5f%%），启动 |iL| 峰值 %.3f A。"
                % (obj["settle_s"] * 1000.0, obj["overshoot_pct"] or 0.0,
                   metrics["V_tail_mean"], metrics["V_tail_error_pct"],
                   metrics["i_abs_max"]))
        else:
            items.append("最终指标：未在 1 s 窗口内进入 ±2% 带，调节时间不可用。")

        items.append(self._channel_mapping_text())

        items.append(
            "耗时：总 %.1f s，其中仿真 %.1f s / %d 次（候选评分窗口 %.3fs，"
            "完整窗口 %.3fs，完整复核前 %d 名）。"
            % (time.perf_counter() - self._wall_start, self._sim_time_s,
               self._sim_count, self._scoring_stop(), self.s.full_stop_s,
               self.s.verify_top_k))

        warm = self._warm_start_report or {}

        if str(self.s.warm_start or "off").strip().lower() == "auto":

            if warm.get("available") and not warm.get("rejected"):
                items.append("warm start：电路指纹 %s 命中历史 task %s，"
                             "已作为起始参数并通过完整复核。"
                             % (warm.get("fingerprint"),
                                warm.get("chosen_task_id")))

            elif warm.get("rejected"):
                items.append("warm start：电路指纹 %s 命中的历史参数**未通过**"
                             "安全试运行（%s），已退回理论初值重新整定。"
                             % (warm.get("fingerprint"),
                                warm["rejected"].get("reason")))

            else:
                items.append("warm start：未命中（%s），按理论初值整定。"
                             % (warm.get("reason") or "无历史记录"))

        verify = self._verify_report or {}

        if verify and not verify.get("skipped"):
            items.append("短窗口复核：%s。" % verify.get("note"))

        if self.theory:
            dv = (self.theory.get("design_params") or {}).get("voltage") or {}
            di = (self.theory.get("design_params") or {}).get("current") or {}
            final_p = final["applied"]["after"]

            def _ratio(a, b):
                return (a / b) if b else float("nan")

            items.append(
                "理论初值 vs 最终参数（倍数）：电压环 Kp×%.3f、Ki×%.3f，"
                "电流环 Kp×%.3f、Ki×%.3f。"
                % (_ratio(final_p.v_kp, dv.get("kp", 0.0)),
                   _ratio(final_p.v_ki, dv.get("ki", 0.0)),
                   _ratio(final_p.i_kp, di.get("kp", 0.0)),
                   _ratio(final_p.i_ki, di.get("ki", 0.0))))

        if not all(checks.values()):
            items.append("未满足项：%s。"
                         % "，".join(k for k, v in checks.items() if not v))

        items.append("整定过程中未保存/覆盖任何 .plecs 模型文件；最终参数仅存在于 "
                     "PLECS 内存与本 JSON 记录中。")

        return items

    # --------------------------------------------------
    # 仅安全检查（不整定，用于验证管线）
    # --------------------------------------------------

    async def safety_only(self) -> dict:
        try:
            await self._bridge.connect()
            await self.preflight()

            if self.s.use_theory:
                await self.theory_stage()

            await self.static_safety_check()
            staging = await self.staged_safety(self.current)

        finally:
            await self._bridge.close()

        return {
            "ok": staging["ok"],
            "staging": staging,
            "safety_report": self._safety_report,
            "params": self.current.as_dict() if self.current else None,
            "pre_state": self._pre_state,
            "records": [r["run_id"] for r in self.records],
        }

    # --------------------------------------------------
    # 端到端
    # --------------------------------------------------

    async def run(self) -> dict:
        try:
            await self._bridge.connect()
            await self.preflight()

            if self.s.use_theory:
                await self.theory_stage()

            warm = await self.warm_start_stage()

            await self.static_safety_check()
            await self.run_baseline()

            # V8.1：历史参数没通过安全试运行 → 立刻退回理论初值重跑基准。
            # 只多花一次分阶段试运行（约 3 s），换掉一个不安全起点。
            if warm.get("available") and not self.baseline_ok:
                note = ((self.records[-1].get("note") if self.records else "")
                        or "分阶段安全试运行未通过")

                self._info("  [warm start] 历史参数未通过安全试运行（%s）"
                           "→ 退回%s"
                           % (note,
                              "理论初值" if self.theory_params is not None
                              else "原起始参数"))

                warm["rejected"] = {"reason": note}

                if self.theory_params is not None:
                    await self._apply_params(self.theory_params)
                    self.s.initial = self.theory_params

                # run_baseline 已把不安全参数塞进 tried，移除以免后续 LLM
                # 被「已试过」误导（那条记录本身仍留在 records 里）
                if (self.tried and self.current is not None
                        and self.tried[-1].key() == self.current.key()):
                    self.tried.pop()

                self.consecutive_aborts = 0
                await self.run_baseline()

            await self.tune()
            self._verify_report = await self.verify_shortlist()
            final = await self.finalize()

        finally:
            await self._bridge.close()

        summary = self._build_summary(final,
                                      self.stop_reason or "未触发停止条件")

        memory_entry = self._memory.remember(summary, task_dir=self._store.dir)
        summary["memory"] = {"file": str(self._memory.path),
                             "task_id": memory_entry.get("task_id")}

        json_path, md_path = self._store.save_summary(summary)
        self._store.append_ledger({
            "task_id": self.s.task_id,
            "finished_at": summary["finished_at"],
            "verdict": summary["verdict"],
            "final_params_text": summary["final_params_text"],
            "candidate_sims": summary["candidate_sims"],
            "success": memory_entry.get("success"),
            "dir": str(self._store.dir),
        })

        self._rule("[7] 结果落盘")
        self._info("  summary.json → %s" % json_path)
        self._info("  summary.md   → %s" % md_path)
        self._info("  台账         → %s" % self._store.ledger_path)
        self._info("  实验记忆     → %s（重启后可读：python -m agent.optimizer.memory）"
                   % self._memory.path)
        self._info("  结论：%s" % summary["verdict"])
        self._info("  停止原因：%s" % summary["stop_reason"])

        return summary


# ---------------------------------------------------------------------------
# 模块级小工具
# ---------------------------------------------------------------------------

def _params_close(a: ParamSet, b: ParamSet, rel: float = 1e-6) -> bool:
    """参数近似相等（PLECS 可能以 float32 存储，不能用精确比较）。"""

    return all(abs(x - y) <= rel * max(1.0, abs(y))
               for x, y in zip(a.as_vector(), b.as_vector()))


def _as_float(value):
    """把 PLECS 读回的值转成 float；None / 非数值（含 'inf' 以外怪值）返回 None。

    用于「可能没探查到」的可选元件参数：拿不到就是 None，绝不填 0/1 冒充真实值。
    """

    if value is None:
        return None

    if isinstance(value, bool):
        return None

    if isinstance(value, (int, float)):
        return float(value)

    try:
        return float(str(value).strip())

    except (TypeError, ValueError):
        return None


def _r(value, digits: int = 4):
    """安全四舍五入（None 透传）。"""

    if value is None:
        return None

    if isinstance(value, (int, float)) and math.isfinite(float(value)):
        return round(float(value), digits)

    return value


def _g(value) -> str:
    """格式化数值用于日志。"""

    if value is None:
        return "-"

    if isinstance(value, (int, float)) and math.isfinite(float(value)):
        return "%.6g" % float(value)

    return str(value)


def _extract_json(text: str) -> dict | None:
    """从 LLM 输出里提取第一个 JSON 对象（容忍 ``` 包裹与前后缀）。"""

    if not text:
        return None

    cleaned = re.sub(r"^```[a-zA-Z]*\s*", "", text.strip())
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")

    if start < 0 or end <= start:
        return None

    try:
        data = json.loads(cleaned[start:end + 1])

    except ValueError:
        return None

    return data if isinstance(data, dict) else None


