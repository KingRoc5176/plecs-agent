# M15.2.2.2.1 `detect_steady_state` 正式接口与参数设计（设计提案，待审核）

> 本文件为**纯设计文档**。本阶段仅读取代码与既有报告，**未修改任何脚本/正式实现/历史数据，未运行任何实验或仿真**。

---

## 1. 现有算法实际行为梳理（以代码为准）

### 1.1 版本演进与语义变化（重要：同名概念在版本间口径不同）

| 概念 | v1 `steady_detect.py` | v2 `..._v2.py` | v3 `..._v3.py` | v4 `..._v4.py` | v5 审计 |
|---|---|---|---|---|---|
| 子窗口判据 | **无** | 仅 `sub_spread`(=S_mean) | S_mean/S_rms/S_pp，`start_sub_mode` 默认 `all3`（**未写入 PARAMS，仅 `params.get` 兜底**，v3 第 124 行） | 同 v3 | 复算验证 |
| 起始确认 | `run >= confirm(5)` 且 trend ∧ long | 同 | 同 + `sub_ok` 必为 True | 同 v3 | 逐窗口 trace |
| `steady_start` | `t0(accept − confirm)` | `t0(max(ok_run_start, accept − confirm))` | 同 v2 + 边界钳制 `reported ≥ previous_end` | 同 v3（另存 `raw_steady_start`） | 索引审计 |
| `detected_at` | **`t1(accept)`（窗口终点）** | `t0(accept)`（窗口起点） | `t0(accept)` | `t0(accept)` + 新增 `detection_confirmed_at = t1(confirm_idx)` | 明确二者不同 |
| 结束判据 | 无（只有单一"首个稳态"） | `compatible = step_ok ∧ sub_ok`（**唯一硬编码**） | `end_mode` 可选 `deviation`(默认)/`step`/`step+sub` | 增 `deviation+pp` / `deviation+rms+pp`，默认 `deviation` | 复算 `inc` |
| 多段 | 否 | 是（含结束确认） | 是 | 是 | — |
| 最小段长 | 无 | `min_segment_s = 0.0005` | 同 | 同 | 验证浮点边界缺陷 |

> **差异 1**：`detected_at` 在 v1 是窗口**终点**、v2 起是窗口**起点**，同名跨版本不可混用。
> **差异 2**：v2 的结束判据硬编码为 `step ∧ sub`（等价 v3 的 `step+sub`），v3 起默认改为 `deviation`。

### 1.2 稳态起始判据（v3/v4 实际计算顺序，逐项来自代码）

对第 k 个外层窗口（`t0(k)=k·dT`，`t1(k)=t0(k)+W`，`dT=step_cycles/f_sw`，`W=window_cycles/f_sw`）：

1. **窗口指标** `window_metrics()`：遍历 time/values 取 `t0 ≤ t ≤ t1`（**双闭**）的样本，梯形积分求
   - `mean = Σ(v_i+v_{i+1})/2·Δt / (t_last − t_first)`
   - `rms = sqrt(Σ(v_i²+v_{i+1}²)/2·Δt / (t_last − t_first))`
   - `pp = max(v) − min(v)`
   - 归一化分母统一用 **实际覆盖跨度**（非名义 W），故支持非均匀采样。
2. **子窗口三指标**（v3 第 59 行起 `sub_metrics()`）：把外层窗口等分 `sub_count=5` 份，每份独立计算 mean/rms/pp，然后
   - `S_mean = (max μ_i − min μ_i) / D`，`S_rms`、`S_pp` 同理，`D = max(pp_outer, |mean_outer|)`
   - `sub_ok`：`start_sub_mode="all3"` → 三者全部 `≤ (1%, 2%, 5%)`；`"mean"` → 仅 S_mean
3. **相邻判据**（第 k 与 k−1）：`d_mean/d_rms/d_pp` 三项相对变化率，阈值 1%/1%/5%；mean 的分母 `floor = max(pp_{k−1}, 1e−12)`（防近零爆炸）
4. **短趋势**（k 与 k−confirm）：三项 ≤ (2%,2%,5%)
5. **长趋势**（k 与 k−long_lookback）：三项 ≤ (2%,2%,5%)；**k < long_lookback 时结果为 `None`（不可判定），不视为通过**
6. **综合**：`complete_ok = step_ok ∧ sub_ok ∧ trend_ok ∧ long_ok`（全部必须为 `True`）
7. **接受**：`run(连续 step_ok 计数) ≥ start_confirm` **且** `complete_ok` ⇒ 产生一个新段

### 1.3 结束判据（v3 `incompatible()`，5 种模式）

| end_mode | 不兼容条件（对段基线 `baseline = accept 窗口的 mean/rms/pp`） |
|---|---|
| `step` | `step_ok is not True` |
| `step+sub` | `step_ok is not True` **或** `sub_ok` 为假 |
| `deviation`（v3/v4 默认） | `abs(mean − baseline.mean) > thr_dev(20%) × baseline.pp` |
| `deviation+pp` | 上式 **或** `abs(pp − baseline.pp) > thr_dev_pp(30%) × baseline.pp` |
| `deviation+rms+pp` | 上式 **或** `abs(rms − baseline.rms) > thr_dev_rms(20%) × baseline.rms` |

### 1.4 结束确认计数规则（v5 已逐项审计，可直接作为正式实现依据）

```
end_run 初始 0；每遇到一个 incompatible 窗口 +1，遇到 compatible 立即清零
end_run >= end_confirm 时判定结束：
    first_bad   = 当前索引 − end_run + 1        （第一个不兼容窗口，计入确认数）
    confirm_idx = first_bad + end_confirm − 1
    last_good   = max(accept_idx, first_bad − 1)
    estimated_end_time     = t1(last_good)
    detection_confirmed_at = t1(confirm_idx)
    end（对外的段结束）= t1(last_good)
```

**关键关系（v5 修订后口径）**：

```
t_confirmed − t_estimated = end_confirm × dT          （W 相消，与 W 无关）
t_confirmed − t_event     = end_confirm × dT + est_err，est_err ∈ (−dT, 0]
```

### 1.5 区间边界修正、最小长度与多段搜索（v3 第 250–327 行）

- **修正**：新段 `raw_steady_start` 若 `< 上一有效段 end`，则 `reported_steady_start = previous_end`，记 `boundary_adjusted=True`、`boundary_adjust=reported−raw`（**原始值保留**，不篡改 `previous_end`）。
- **有效性**：`length = (end 或 data_end) − reported`；`valid = length >= min_segment_s`；**注意 327 行为严格比较，无浮点容差**（见差异 3）。
- **多段**：段结束后 `in_steady=False`、计数器清零，**继续向后搜索**下一段；数据末尾仍在稳态态 ⇒ `end_confirmed=False`，`end_time` 取 `data_end`（且必须标记为"未确认"）。

### 1.6 非均匀采样的时间加权

全部指标基于**真实 time 数组**梯形积分，并按**实际样本覆盖跨度**归一化；`t0/t1` 只是窗口的**名义网格边界**，不是采样点时刻（正式文档必须区分，见第 4 节字段定义）。

### 1.7 报告与代码的差异清单（必须列出，不自行取舍）

| # | 差异 | 代码事实 | 报告/设计要求 | 处理建议 |
|---|---|---|---|---|
| 1 | 子窗口阈值 | v3/v4 `PARAMS` 用 **A 组**：`thr_sub_mean=1%`、`thr_sub_rms=2%`、`thr_sub_pp=5%` | M15.2.2.1.3 的 exp4 建议 **B/C 组**：1.18%/1.14%/0.21% | 正式实现**暴露为参数**，默认取 A（已跑通全部算例），文档注明 B 为"严格档"；两者在真实数据上稳态误拒率均为 0% |
| 2 | trend 与 long 阈值 | 代码**共用同一组**阈值（v1 `thr_run_*`、v3 `thr_trend_*`） | 本设计清单要求 `trend_*` 与 `long_*` **分成两组** | 代码目前未分离；建议正式实现**分离为两组**（默认同值 2%/2%/5%），属纯参数化，不改数学定义 |
| 3 | 最小段长浮点比较 | `length >= min_segment_s`（严格） | 需容差 | C2 案例（0.0055−0.0050=0.0004999999999999996）被判无效；正式实现应 `length >= min_segment_s − 1e−12` 并在文档声明"边界相等视为有效" |
| 4 | `invalid_reason` | 仅 v4 的 `finalize()` 纯函数有 | 设计要求明确无效原因 | `detect()`/`detect_v4()` **未输出原因**；正式实现需补齐 |
| 5 | `start_sub_mode` | 未写入 `PARAMS`，靠 `params.get(..., "all3")` | 应作为显式参数 | 正式实现必须显式声明默认值 |
| 6 | 受影响窗口数公式 | v4 曾用 `ceil((D+W)/dT)` | v5 证明非网格相位偏差 −1 | 正式实现若需该统计，须用 v5 的 `N_geom = k_max − k_min + 1`（左闭右闭 ∩ 左闭右开） |
| 7 | `detected_at` 口径 | v1=`t1`，v2+`=t0` | — | 正式接口必须**同时**提供 `detected_at(=t0)` 与 `detection_confirmed_at(=t1)`，禁止混用 |
| 8 | 段结束 vs 段起点关系 | 无钳制时 `estimated_end_time = steady_start + W` | — | 文档需说明该恒等式，避免使用者误判"结束时间偏后 0.5 ms" |

---

## 2. 正式 MCP 工具接口定义

### 2.1 签名（建议）

```python
@mcp.tool()
def detect_steady_state(
    channel_index: int = 0,
    switching_frequency_hz: float = 20000.0,
    window_cycles: int = 10,
    step_cycles: int = 1,
    min_segment_cycles: int = 10,
    end_mode: str = "deviation+pp",
    end_confirm: int = 20,
    start_confirm: int = 5,
    long_lookback_cycles: int = 20,
    strict_start: bool = True,
    threshold_profile: str = "default",   # "default" | "strict"
    verbose: bool = False,
) -> str
```

设计取舍说明：

- **数据来源**：与现有 `analyze_waveform` / `plot_waveform` 一致，直接读全局 `latest_simulation`（内存），**不接受用户上传 Time/Values**，因此首参为 `channel_index`，默认 `0`，与 `analyze_waveform`、`plot_waveform` 保持一致（beyond 三个工具都是 `channel_index: int = 0`）。
- **返回类型**：`-> str`（纯文本报告），与 `get_component` / `analyze_waveform` / `list_simulation_runs` / `load_simulation_run` 一致；**不使用** `structured_output=False`（那是 `plot_waveform` 为了返回图片才需要）。
  - 同时内部算法函数返回 `dict`，便于将来若需结构化输出时零成本切换（不在本阶段暴露 JSON 返回）。
- **`strict_start`（bool）与 `start_sub_mode`（str）的取舍**：算法只有两个有效取值（`all3` / `mean`），用 bool 可避免用户输入非法字符串；文档中注明 `True ↔ all3`、`False ↔ mean`。
- **不暴露的参数**：见第 3 节 C/D 类，理由同步给出。

### 2.2 与现有工具的调用约定一致性

| 约定 | 现有工具 | 本工具 |
|---|---|---|
| 数据来源 | `latest_simulation`（`source_kind` / `source_run_id` 可追溯） | 同 |
| 通道索引基数 | 0（`analyze_waveform`、`plot_waveform`） | 0 |
| 开关频率默认 | `analyze_waveform`：20000.0 | 20000.0 |
| 无数据时返回 | 文本提示，不抛异常 | 同 |
| 异常时返回 | `分析失败：<type>: <msg>` 文本 | 同（`检测失败：...`） |

---

## 3. 参数分类与默认值建议

### 3.1 分类

| 类别 | 参数 | 理由 |
|---|---|---|
| **A 必须暴露** | `channel_index`、`switching_frequency_hz`、`window_cycles`、`step_cycles`、`min_segment_cycles`、`end_mode`、`end_confirm` | 这些参数直接决定"窗口定义"与"灵敏度/延迟"的物理含义；不同模型/工况必须可调，否则结果不可解释 |
| **B 建议暴露** | `start_confirm`、`long_lookback_cycles`、`strict_start`、`threshold_profile` | 影响检出不敏感度与延迟；以"档位"（`threshold_profile`）替代 12 个独立阈值，避免参数爆炸 |
| **C 内部固定** | `subwindow_count=5`、短趋势回看=`start_confirm`、`thr_dev=20%`、`thr_dev_pp=30%`、`thr_dev_rms=20%`、浮点容差 `1e-12` | 实验显示这些量在合理区间内不敏感；暴露反而增加误用风险 |
| **D 暂不支持** | 多通道联合判定、自动估计 `f_sw`、频谱/窄带检测（10 kHz 盲区）、段合并/最小间隔、非整数倍周期的窗口 | 尚无实验证据，M15.2.2.1 明确标注为盲区/未解决 |

### 3.2 默认值建议表（全部来自已跑通的实验，不凭空指定）

| 参数 | 候选默认值 | 实验依据 | 风险 / 限制 | 是否建议冻结 |
|---|---|---|---|---|
| `window_cycles` | **10**（500 µs @20 kHz） | v1–v5 全部实验均用 10；真实数据 sub_spread 稳态段 max 0.59% vs 过渡段 16.9% | 窗口越短越灵敏但噪声大；换 `f_sw` 后实际时长随之变化 | ✅ 冻结（可覆盖） |
| `step_cycles` | **1**（50 µs） | 全部实验；步长=1 时 `t_confirmed−t_estimated = ec·dT` 最细 | 步长↑ 则检测延迟↑；与 `end_confirm` 有耦合 | ✅ 冻结（可覆盖） |
| `start_confirm` | **5** | v1–v4 全部算例（A–T、M–T）均用 5；`run>=5` 后才允许接受 | 太小易受偶然抖动触发；太大延迟↑ | ✅ 冻结 |
| 短趋势回看 | **= `start_confirm`（5 窗口）** | 代码固定（v3 第 166 行 `triple(index, params["confirm"])`） | 与 `start_confirm` 耦合，非独立参数 | ✅ 内部固定 |
| `long_lookback_cycles` | **20**（1 ms） | v4 O 算例：20/40/80 对比；真实数据 20→起点 6.15 ms、40→7.15、80→8.75 ms | 越大越保守（起点越晚），且要求数据跨度 ≥ `long_lookback`×dT | ✅ 建议冻结 20，允许覆盖 |
| `subwindow_count` | **5** | v3/v4 全部子窗口实验（X/Y/Z/AA/AB）均用 5（每子窗 2 个开关周期） | 与开关周期呈整数关系；改 3/4 未测 | ✅ 内部固定 |
| `strict_start`（子窗口模式） | **True（all3）** | v4 exp3：all3 相较 mean-only 多拦截 200 Hz / 1 kHz 幅度调制 2 例，且真实稳态区 68 窗全部通过 | 更严 ⇒ 可能漏检轻度纹波变化（V 算例 0.5 A/ms 直接被拒） | ✅ 建议冻结 True |
| `thr_step_mean / rms / pp` | **1% / 1% / 5%** | 真实数据稳态段单步变化 0.074%/0.069%/0.046%，过渡段 3–33% | 阈值基于 −3 A、pp≈3.1 A 标定；换量级须重标 | ⚠️ 冻结为"default 档" |
| `thr_trend_*`（短） | **2% / 2% / 5%** | 与上同源；v3 全部算例 | 同上 | ⚠️ default 档 |
| `thr_long_*`（长） | **2% / 2% / 5%**（当前与短趋势**共用**） | v4 O 算例证明长趋势是拒绝 K2 漂移的唯一手段 | 代码尚未分离两组阈值（差异 2） | ⏳ **待定**（建议分离但值同 default） |
| `thr_sub_mean / rms / pp` | **1% / 2% / 5%**（A 组） | v3/v4 全部算例 | v4 exp4 建议更严的 B 组 1.18%/1.14%/0.21%（稳态误拒率同为 0%） | ⏳ **待定**（见差异 1，建议以 `threshold_profile` 双档包含） |
| `end_mode` | **`deviation+pp`** | v4 U 算例：`deviation` 漏检纹波阶跃（1 段不结束）；`step`/`step+sub` 对短扰动敏感/产生伪段；`deviation+pp` 在 U/V 正确且在 ec=20 下 W 抗扰 | 单模式无法兼顾；`deviation+rms+pp` 与 `deviation+pp` 在本组用例上等价 | ✅ 建议冻结（可覆盖） |
| `end_confirm` | **20**（1 ms） | v4 exp2：ec=5/10 对 5–500 µs 扰动 **20/20 误结束**；ec=20 仅 1/20（且位置敏感，见风险） | 结束延迟 ≈ ec×dT（20×50 µs≈1 ms）；**位置敏感性**：500 µs 扰动 `inc∈{19,20}`，仅 inc=20 的位置触发 | ⚠️ 建议默认 20，但**必须**在文档标注位置敏感性 |
| `min_segment_cycles` | **10**（0.5 ms） | v3/v4 `min_segment_s=0.0005`；v5 E3 单元测试 5/5 通过（含边界） | 浮点边界需容差（差异 3） | ✅ 冻结（可覆盖） |
| `deviation_threshold` | **20%**（×baseline.pp） | v4 U/N/M/T 全部算例；真实数据无假结束 | 相对基线 pp，故与量级无关；但对"均值不变只有纹波变化"无效（需 +pp） | ✅ 内部固定 |
| `end_pp_threshold` | **30%**（×baseline.pp） | v4 U（pp 3→8 A，偏离 167%）检出；W 短扰动误判靠 ec 抑制 | 与 `end_confirm` 强耦合 | ✅ 内部固定 |
| `end_rms_threshold` | **20%**（×baseline.rms） | 与 `deviation+pp` 等价组 | 同上 | ✅ 内部固定 |

---

## 4. 正式输出结构设计

### 4.1 每段字段（内部 `dict`，与文本报告一一对应）

| 字段 | 类型 | 精确含义与时间口径 | 计算来源 |
|---|---|---|---|
| `segment_index` | int | 段序号，从 **0** 开始（与 `channel_index` 一致的 0 基约定） | 枚举 |
| `raw_steady_start` | float | **未做边界修正**的估计起点 = `t0(max(ok_run_start, accept − start_confirm))`，是**窗口网格时刻**（`k·dT`），非采样点时刻 | v3 `detect()` 第 248 行 |
| `reported_steady_start` | float | 边界修正后的**对外起点** = `max(raw_steady_start, 上一有效段 end)`；对外字段 `steady_start` 即此值 | 同 ± 修正逻辑 |
| `steady_start` | float | **= `reported_steady_start`**（在输出中显式给出别名，避免使用者直接读 raw） | 同上 |
| `candidate_start` | float | 首个 `complete_ok=True` 窗口的起点 `t0(candidate_idx)`；可能 **≤** `steady_start`（无钳制时二者关系取决于 `ok_run_start`） | v3 第 274 行 |
| `ok_run_start` | float | 相邻判据连续成立的最早窗口起点 | v3 第 275 行 |
| `detected_at` | float | **算法确认"进入稳态"的时刻** = `t0(accept)`（接受窗口**起点**）；v1 曾用 `t1`，已统一为 `t0` | v3 第 277 行 |
| `detected_window_end` | float | `t1(accept)` = `detected_at + W`（保留旧口径，便于与 v1 对照） | v3 第 278 行 |
| `end_time` | float \| None | **估计的段结束时刻** = `t1(last_good)`（窗口终点网格时刻）；**未确认结束时必须为 `None`**，不得用 `data_end` 冒充"结束" | v3 `end` 字段 |
| `end_confirmed` | bool | 是否通过"连续 `end_confirm` 个不兼容窗口"确认结束 | v3 第 306 行 |
| `detection_confirmed_at` | float \| None | **算法真正能宣布结束的时刻** = `t1(confirm_idx)`；`end_confirmed=False` 时为 `None` | v4 新增 |
| `confirmation_latency_s` | float \| None | `detection_confirmed_at − end_time`，恒等于 `end_confirm × dT`（v5 修订口径） | 派生 |
| `segment_duration_s` | float | `(end_time if end_confirmed else 数据末尾) − steady_start`；**未确认结束**时应同时给出 `duration_to_data_end=True` 标记 | 派生 |
| `baseline_mean` / `baseline_rms` / `baseline_pp` | float | 接受窗口（`accept_idx`）的窗口指标，作为结束判据的基线；来自**梯形积分**，非采样点算术平均 | v3 第 274–278 行 |
| `start_idx` / `accept_idx` / `end_idx` | int | 对应窗口索引，便于与外部逐窗口表核对 | v3 |
| `boundary_adjusted` | bool | 是否发生边界钳制 | v3 第 272 行 |
| `boundary_adjust_s` | float | `reported − raw`（≥ 0） | v3 第 273 行 |
| `valid` | bool | `length >= min_segment_s − 1e−12`（**正式实现须加容差**） | v3 第 327 行 + 修正 |
| `invalid_reason` | str | `valid=False` 时的原因（负长度 / 短于最小长度）；**当前仅 v4 `finalize()` 有，正式实现需补齐** | v4 第 164 行 |
| `actual_samples_in_window` | int | `accept` 窗口内的实际采样点数，用于判断"名义窗口 vs 实际覆盖" | 可选，建议加 |

### 4.2 整体返回结构

```python
{
  "status": "ok" | "no_data" | "no_segment" | "error",
  "model_name": "双向DCDC",
  "channel_index": 0,
  "source_kind": "restore",
  "source_run_id": "run_20261104_220410_30dec9",
  "sample_count": 5587,
  "time_start_s": 0.0,
  "time_end_s": 0.01,
  "window": {"w_cycles": 10, "step_cycles": 1, "dT_s": 5e-5, "W_s": 5e-4,
             "window_count": 191, "nominal_grid": True},
  "params_effective": { ... 实际生效的全部参数（含内部固定值） ... },
  "segment_count": 1,
  "segments": [ {... 4.1 字段 ...} ],
  "warnings": ["...位置敏感性提示...", "...10 kHz 盲区提示..."],
  "error": None
}
```

### 4.3 文本报告（对外 `-> str`）建议格式

```
稳态识别结果
模型：双向DCDC ｜ 通道 1 ｜ 数据来源：restore（run_20261104_220410_30dec9）
数据：5587 点 ｜ 0.000000 ~ 0.010000 s ｜ 非均匀采样
窗口：10 周期(500.000 µs) ｜ 步长 1 周期(50.000 µs) ｜ 网格窗口数 191
判据：start_confirm=5, long_lookback=20, strict_start=True(all3), end_mode=deviation+pp, end_confirm=20

找到 1 个稳态区间：
[1] 区间 0.006150 s ~ 0.010000 s（未确认结束，持续至数据末尾 0.003850 s）
    起点(修正后) 0.006150 s ｜ 原始起点 0.006150 s ｜ 边界修正 否
    确认进入 0.006400 s（窗口终点 0.006900 s）
    基线 mean/rms/pp = -2.9912 / 3.1234 / 3.1060
    窗口索引 start=123, accept=128
提示：
 - end_time=None 表示"未确认结束"，不代表稳态在数据末尾终止
 - 本算法对纹波幅度缓慢变化、低频 AM（尤其 10 kHz 与子窗口同周期）存在盲区
```

---

## 5. 异常与边界处理规则（15 项）

| # | 情形 | 处理策略 | 返回 |
|---|---|---|---|
| 1 | 无可用仿真数据（`latest_simulation is None`） | 直接返回 | `status=no_data` + 文本「没有可分析的仿真数据，请先调用 simulate_model 或 load_simulation_run。」 |
| 2 | `channel_index` 越界（<0 或 ≥通道数） | 不改动任何状态 | 文本「通道索引无效。当前共有 N 个输出通道，有效索引为 0～N−1。」 |
| 3 | Time/Values 长度不一致 | **不静默**，拒绝计算 | 「数据长度不一致：时间序列 X 点，通道 Y 点。」 |
| 4 | 时间戳重复或倒序 | **抛出并捕获为错误**（不得跳过） | 「时间戳重复或倒序：t[i−1]=… → t[i]=…」（v3 `validate_series()` 同规则） |
| 5 | 采样时间不均匀 | **正常处理**：所有指标用真实 time 梯形积分 + 实际覆盖跨度归一化；报告中标注"非均匀采样" | `status=ok`，`warnings` 追加 |
| 6 | 数据跨度 < 一个窗口（`T < W`） | 无法生成任何窗口 | `status=no_segment` + 「数据跨度 X s 小于一个分析窗口 Y s，无法识别稳态。」 |
| 7 | 数据不足以满足长趋势回看（窗口数 ≤ `long_lookback`） | 所有窗口 `long_ok=None` ⇒ **永不满足 complete_ok** | `status=no_segment` + 「窗口数 N ≤ long_lookback M，长趋势判据不可判定。」（明确说明是"数据不足"而非"不存在稳态"） |
| 8 | 未找到稳态区间 | 返回空列表 | `status=no_segment` + 「未检测到满足判据的稳态区间。」+ 提示可放宽的参数 |
| 9 | 只找到 1 个区间 | 正常输出 | `segment_count=1` |
| 10 | 找到多个区间 | 全部输出（按时间升序），并做重叠检查 | `segment_count=n` |
| 11 | 区间修正后短于最小长度 | `valid=False` + `invalid_reason`；**不进入"有效区间"列表**，但保留在 `rejected_segments` 中供诊断 | 文本中「已剔除 M 个无效短段」 |
| 12 | 修正后区间重叠 | 边界钳制保证 `reported ≥ previous_end`；仍需**自动重叠检查**，若仍重叠 ⇒ 视为内部错误，截断后者并 `warnings` 记录 | 正常返回 + 警告 |
| 13 | 最后一个区间未确认结束 | `end_time=None`、`end_confirmed=False`、`segment_duration_s` 明确标注"至数据末尾" | 文本显式写「未确认结束」 |
| 14 | 参数为零/负数/NaN/∞ | 参数校验阶段拒绝（`start_confirm ≥ 1`、`end_confirm ≥ 1`、`window_cycles ≥ 2`、`step_cycles ≥ 1`、`min_segment_cycles ≥ window_cycles`、`long_lookback_cycles ≥ 1`、`f_sw > 0` 且有限、阈值 ∈ (0,1]） | 文本指明具体非法参数名与要求 |
| 15 | 窗格浮点边界（`k·dT` 累加误差、`length == min_length`） | ① `t0` 用 `data_start + k·dT` 而非反复累加；② 时间比较用 `±1e−12` 容差；③ 最小段长用 `length >= min_length − 1e−12` | 不影响正常结果，消除 C2 类误判 |

**补充原则**：所有异常**统一在工具层捕获**并转成文本（与现有 `analyze_waveform` 的 `except` 风格一致），**绝不向 MCP 客户端抛栈**；但内部纯函数层应**抛异常**（便于单元测试），由包装层转换。

---

## 6. 内部函数分层设计（正式实现建议，非照搬实验脚本）

> 原则：**纯函数 + 显式参数**，不读全局、不写文件、不打印；仅第 9 层接触 `latest_simulation` 与 MCP。

| 层 | 函数（建议名） | 输入 | 输出 | 职责 / 抛错 |
|---|---|---|---|---|
| 1 输入校验 | `_validate_input(sim, channel_index, cfg)` | `latest_simulation`, 通道号, 参数 | `(time, values)`, `window_spec` | 判空、通道越界、长度一致、**时间严格递增**、有限性、参数合法性；非法 ⇒ 抛 `ValueError` |
| 2 窗口生成 | `_build_windows(time, spec)` | time 数组、`(W, dT)` | `list[Window]`，每个含 `idx, t0, t1, lo, hi`（`lo/hi` 为**样本索引区间**，用 `bisect` 得到） | 只做网格与索引定位；`t0 = data_start + k·dT`（**避免累加误差**） |
| 3 指标计算 | `_metrics(time, values, lo, hi)` | 样本索引区间 | `mean, rms, pp, n, cover0, cover1` | 梯形积分 + 实际跨度为分母；**双闭区间语义**（`lo..hi` 含两端） |
| 4 子窗口指标 | `_sub_metrics(time, values, window, spec)` | 窗口对象 | `S_mean, S_rms, S_pp` | 等分 `subwindow_count` 份，每份复用第 3 层；分母 `D = max(pp, |mean|)` |
| 5 判据评估 | `_evaluate(windows, cfg)` | 窗口列表（已含指标） | 就地补充 `d, step_ok, trend, trend_ok, long, long_ok, sub_ok_*, sub_ok, complete_ok` | 纯计算；`long_ok=None` 表示"不可判定"（**不得当 True**） |
| 6a 起始识别 | `_find_starts(windows, cfg)` | 已评估窗口 | `list[raw_segment]` | 维护 `run`、`ok_run_start`、`candidate_idx`；边界钳制（`reported ≥ previous_end`）；段结束后继续搜索 |
| 6b 结束识别 | `_is_incompatible(window, baseline, cfg)` + 在 6a 内的计数 | 单窗口 + 基线 | `bool` | 5 种 `end_mode` 分支；`end_run >= end_confirm` 触发；记录 `first_bad/confirm_idx/last_good` |
| 7 区间收尾 | `_finalize_segments(raw, data_end, cfg)` | 原始段列表 | 段列表（含 `reported/valid/invalid_reason`）+ `rejected` | 边界钳制、最小长度（**含 1e−12 容差**）、重叠自检 |
| 8 汇总 | `_summarize(segments, meta, cfg)` | 段列表 + 元数据 | 完整 `dict`（第 4.2 节结构） | 派生字段（`confirmation_latency_s`、`segment_duration_s`）、`warnings` |
| 9 工具包装 | `detect_steady_state(...) -> str` + `_format_report(dict) -> str` | 工具参数 | 文本报告 | 读取 `latest_simulation`、调用 1→8、把异常转为文本；**唯一与 MCP/全局交互的层** |

**相对实验脚本的改进点**（不改变数学定义）：
1. 实验脚本里 `window_metrics()` 每次都线性扫描全表；正式实现把第 2 层定位好的 `lo/hi` 传给第 3 层（`bisect` 定位，样本集合完全一致）；
2. 实验脚本中 `start_sub_mode` 靠 `params.get` 兜底、`thr_trend_*` 与 `thr_long_*` 共用——正式实现把二者显式化（见第 3 节 ⏳ 待定项）；
3. 实验脚本缺 `invalid_reason`、缺容差——正式实现补齐（差异 3/4）；
4. 参数合并为一个 `SteadyConfig` dataclass，避免 20 个位置参数在层间传递出错。

---

## 7. 性能与数据量评估

### 7.1 当前数据规模

| 项 | 值 |
|---|---|
| 采样点数 `N` | **5587**（自适应步长，非均匀；步长 1.08e-19 ~ 2.0e-6 s，均值 1.79e-6 s） |
| 时间跨度 `T` | 0.01 s |
| 窗口 `W` / 步长 `dT` | 500 µs / 50 µs |
| **窗口数** | `floor((T − W)/dT) + 1 = 191` |
| 每窗口实际样本数 | 267–281（**远小于** 名义 `W/dT = 10` 个步长对应的样本量，因 dt 非均匀） |

### 7.2 复杂度（现有实验实现）

- 第 3 层每次调用线性扫描全部 `N` 个样本 ⇒ **O(N)**；
- 每窗口调用 1（外层）+ 5（子窗口）= **6 次** ⇒ 总样本访问 ≈ `191 × 6 × 5587 ≈ 6.4×10^6`；
- 梯形积分循环 ≈ `191 × 6 × 280 ≈ 3.2×10^5`；
- 多段识别：对 191 个窗口单次遍历，`O(窗口数)`，可忽略。

**实测代理（不重跑，取自 M15.2.2.1.4 脚本运行时间）**：v4 脚本约 89 次检测（2001 点合成序列，190 窗口，每窗口 6 次全表扫描 ≈ 2.3×10^6 访问）总耗时 ≈ 100 s ⇒ **≈1.1 s / 次**，即 ≈0.48 µs/访问。
⇒ 真实数据（6.4×10^6 访问）估计 **≈3 s**（Python 3.14、纯解释执行）。

### 7.3 内存

| 项 | 估计 |
|---|---|
| `windows` 列表（191 个 dict，含 6 指标 + 8 标志） | ≈ 0.2–0.4 MB |
| 单次窗口切片（约 280 个 float） | ≈ 2–3 KB × 6（瞬时，可回收） |
| 峰值额外内存 | **< 10 MB**（相对 `latest_simulation` 自身 ~5–8 MB，可忽略） |

### 7.4 优化建议（**只改工程实现，不改数学定义**）

| 优化 | 做法 | 等价性保证 | 预期收益 |
|---|---|---|---|
| **样本区间缓存** | 第 2 层用 `bisect_left(time, t0)` / `bisect_right(time, t1)` 得到 `lo/hi`，第 3/4 层只用 `lo..hi` 切片 | 与"线性过滤 `t0 ≤ t ≤ t1`"**完全等价**（time 严格递增已由第 1 层保证） | 每窗口 O(N) → O(log N + n_w)，总量从 6.4×10^6 降到 ≈3.2×10^5 ⇒ **≈0.2–0.4 s** |
| 指标只算一次 | 外层指标与子窗口指标共享同一次样本切片 | 同 | 避免 6 次切片分配 |
| 避免 `t0` 累加 | `t0 = data_start + k·dT` | 消除浮点漂移（差异 15） | 正确性收益 |
| 超长数据保护 | `N > 2×10^6` 时提示"增大 step_cycles 或缩短时间窗" | — | 防内存/时延失控 |

**不采用**的优化（会改变数学定义，禁止）：合并相邻窗口、抽样跳窗、用 FFT 近似 pp、把非均匀采样重采样为均匀网格。

---

## 8. 已知盲区与风险（必须在文档与工具输出中披露）

| # | 盲区/风险 | 实验依据 | 影响 | 缓解 / 备注 |
|---|---|---|---|---|
| 1 | **均值不变、纹波幅度变化**可绕过 `deviation` | v4 U（pp 3→8 A）：`deviation` 判 1 段不结束；`deviation+pp` 正确 | 漏报"纹波异常放大" | 默认 `end_mode=deviation+pp` |
| 2 | **极缓慢漂移**可被接受 | v4 O：40 A/s @ lb=20 先接受（1 ms 内漂移 1.3% < 2%），后被 end 判据拆段；≥100 A/s 直接拒绝 | 起点可能偏早 | 增大 `long_lookback_cycles`（40/80）或收紧 `thr_long_*` |
| 3 | **10 kHz 振荡与 100 µs 子窗口同周期 ⇒ 结构性盲区** | v3/v4 X、AA-10 kHz：`mean-only` 与 `all3` **均误判为稳态** | 可能漏检 10 kHz 低频振荡 | 需频谱/窄带能量检测（**未验证**，不进入本阶段） |
| 4 | **周期性幅度调制（方波式 pp 变化）**在电平内部无法被起始判据识别 | v3 Z：2 ms 方波 pp，起始判据漏检，仅跳变处由 end 判据捕获 | 段内可能含两个不同纹波电平 | 需"段内基线漂移检查"（未验证） |
| 5 | **`end_confirm` 的位置敏感性** | v4/v5/v1.6：500 µs 扰动 `inc∈{19,20}`，仅 inc=20 的位置触发（`>=` 判据） | 同幅同宽扰动，位置不同结论不同 | 提高 `end_confirm` 到 ≥ `inc_max+1`（但延迟线性增加）；或改判据（未验证） |
| 6 | **慢漂移会被拆成多段** | v4 O：40 A/s 出现 2 段，段 1 end 6.55 ms 与段 2 起点 6.35 ms 原本重叠 0.2 ms | 段数偏多、边界需钳制 | 已用边界钳制修正（v3/v4）；是否合并由使用者判断 |
| 7 | **阈值仅在本模型标定** | 全部实验基于 −3 A、pp≈3.1 A、20 kHz、10 ms | 换模型/量级不可直接套用 | 文档与报告必须声明；建议增加"标定提示" |
| 8 | **事件相位导致估计误差** | v5 exp2：`est_err ∈ (−dT, 0]`，最大 −40 µs | 用户若把 `est_end` 当真实事件时刻会偏早 | 输出同时给 `est_end` 与 `detection_confirmed_at`，并说明关系 |
| 9 | **窗口双闭端点使受影响窗口 +1** | v5 exp4：`[t0,t1]` 闭 ∩ `[s,e)` ⇒ 网格相位时窗口数比"直觉"多 1 | 位置敏感性的一部分 | 用 v5 的 `N_geom` 公式统计 |
| 10 | **无多通道联合判据 / 无自动 `f_sw` 估计** | 未实现 | 多通道需逐个跑；`f_sw` 需用户给定 | 第 3 节 D 类（暂不支持） |

---

## 9. 尚未解决的设计问题（需人工决策，不在本阶段自定）

| # | 问题 | 选项 | 建议倾向 |
|---|---|---|---|
| 1 | 子窗口阈值用 A 组（1%/2%/5%）还是 B 组（1.18%/1.14%/0.21%）？ | A：全部算例已跑通；B：真实数据稳态误拒率同为 0%，但过渡区误接受率略高（8.94% vs 6.50%，因 mean 放宽） | 以 `threshold_profile` 双档暴露，默认 A |
| 2 | `thr_trend_*` 与 `thr_long_*` 是否分离？ | 现共用一组；分离更灵活但增加参数 | 分离，默认同值 |
| 3 | 位置敏感性是否需要缓解？ | ①仅文档披露；②提高 `end_confirm`；③改用"扰动持续时间内恢复"判据 | 本阶段建议 ①，②③需新实验 |
| 4 | 10 kHz 盲区是否在本工具内解决？ | ①不解决，文档披露；②加窄带检测（未验证） | ① |
| 5 | `min_segment_cycles` 是否允许 < `window_cycles`？ | ①强制 `min_segment_cycles ≥ window_cycles`；②允许但产生"短段" | ①（避免无意义短段） |
| 6 | 段是否需要合并（如慢漂移拆出的 2 段）？ | ①不合并；②合并间隔 < 阈值的相邻段 | ①（保持与实验一致） |
| 7 | 是否输出 `verbose` 逐窗口表（191 行起）？ | ①默认关，仅在 verbose=True 时输出；②固定输出前 N 行 | ① |
| 8 | 新增工具后 MCP 工具数为 7 | —— | 需你确认是否接受（现为 6） |

---

## 10. 推荐的正式实现顺序（分批可回归）

| 批次 | 内容 | 验收方式 |
|---|---|---|
| **P1** | 第 1/3/4 层（校验 + 指标 + 子窗口指标）纯函数 | 单元测试：用手工构造信号（常数、三角波、非均匀 dt）逐项核对 mean/rms/pp 与解析值 |
| **P2** | 第 2 层窗口生成（`bisect` 定位） | 与"线性过滤"实现逐窗口对比，要求样本集合**完全一致**（191 窗口全等） |
| **P3** | 第 5 层判据评估 | 与 v4 `evaluate()` 在真实数据 + 20 个合成算例上逐字段比对（差异 = 0） |
| **P4** | 第 6a/6b 层（起始 + 5 种结束模式） | 与 v4 `detect_v4()` 逐段比对（`steady_start`/`detected_at`/`end`/段数），差异 = 0 |
| **P5** | 第 7 层 `finalize`（含 1e−12 容差 + `invalid_reason`） | 复现 v5 E3 的 C1–C5 五例；C2 由"无效"变为"有效"属**预期变更**，需单独确认 |
| **P6** | 第 8 层汇总 + 第 9 层 MCP 包装 | 真实数据端到端：期望 `segment_count=1`、`steady_start=0.006150`、`detected_at=0.006400`、`end_confirmed=False` |
| **P7** | 文档与工具描述、盲区提示文案 | 人工审阅 |

---

## 11. 交付与保护核验（本阶段实测）

| 核验项 | 实测值 | 结论 |
|---|---|---|
| 本文件 | `test\m15_2_2_2_1_interface_design.md`，**33,886 B / 379 行**（追加本节后略增） | ✅ 唯一新增产物 |
| `server\mcp_server.py` | `F58C258776EBED0916CAFEABF75A6C052E69624567C8ACC6B2C2145266FBDF40` | ✅ 未修改 |
| v1 `m15_2_2_1_steady_detect.py` | `125F0A071A5DD557…` | ✅ 未修改 |
| v2 `m15_2_2_1_2_steady_v2.py` | `2C60C550BB9A354A…` | ✅ 未修改 |
| v3 `m15_2_2_1_3_steady_v3.py` | `E7883E2FF4BBBD47…` | ✅ 未修改 |
| v4 `m15_2_2_1_4_steady_v4.py` | `2850968209E75F1F…` | ✅ 未修改 |
| v5 `m15_2_2_1_5_audit_v4.py` | `84395AC251E32066…` | ✅ 未修改 |
| `m15_2_2_1_6_review.md` | `C6E6571AE4B216C7…` | ✅ 未修改 |
| `results\latest_simulation.json` | `B26683E687D2D8D2A4403F762B5B7485…` | ✅ 未修改 |
| `results\runs\` / `results\waveforms\` | **1** 个 JSON / **9** 张 PNG | ✅ 未增删 |
| MCP 工具数量 | **6**（get_component / simulate_model / analyze_waveform / list_simulation_runs / load_simulation_run / plot_waveform） | ✅ 未新增（正式实现后将为 7，见第 9 节第 8 项） |
| MCP Server 进程 | PID **25636**，启动 2026-11-05 13:27:33 | ✅ 未重启 |
| PLECS RPC / 仿真 / `plecs.set` | 本阶段**零调用**（仅读取本地文件与哈希） | ✅ 未违反 |

> 本文件自身的 SHA256 无法写入正文（自引用会改变哈希），在交付报告中给出。

---

## 12. 一句话结论

现有 v1–v5 代码的**数学定义已足够稳定**（起始判据 6 层、结束判据 5 种、边界钳制 + 最小长度、多段搜索、真实时间梯形积分），可直接抽为纯函数；
正式实现的关键改动只有 **3 项工程修正**（`bisect` 定位、浮点容差、`invalid_reason`）+ **2 项待定参数决策**（子窗口阈值档位、trend/long 阈值是否分离）+ **7 项必须披露的盲区**；工具接口应保持与现有 6 个工具一致的风格（`channel_index=0`、`-> str`、异常转文本），新增工具后工具总数为 **7**。
