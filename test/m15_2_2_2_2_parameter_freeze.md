# M15.2.2.2.2 `detect_steady_state` 参数与时间语义冻结稿（待人工审核）

> 本文件为**规范冻结草案**。本阶段仅读取代码/既有文档并新建本文件；**未修改任何脚本、正式实现、历史数据，未运行实验或仿真**。
> 依据：`test\m15_2_2_2_1_interface_design.md`（下称"设计稿"）、`test\m15_2_2_1_6_review.md`（下称"修订稿"）、v1–v5 实验脚本、`server\mcp_server.py`。

---

## 0. 代码核对结论（与设计稿不一致处，逐条记录，不掩盖）

| # | 项目 | 代码事实（含行号） | 设计稿/冻结规范 | 处理 |
|---|---|---|---|---|
| D1 | 窗口网格生成 | v3 `build_windows()` 第 90–102 行：`start = t[0]`，循环内 `start += stride`（**浮点累加**） | 设计稿要求 `t0(k) = data_start + k·dT` | **冻结采用 `data_start + k·dT`**；实测累加误差量级 ≤1e−17 s（相对 dT 约 2e−13），不影响历史结果，但正式实现必须改用乘法形式 |
| D2 | `end_confirm` 默认值 | v3/v4 `PARAMS["end_confirm"] = 5`（第 51 行） | 设计稿推荐 **20**（v4 exp2 依据） | **冻结默认 20**；代码现值 5 仅属"实验默认"，正式实现必须显式设为 20 |
| D3 | 最小段长度单位 | 代码为绝对时间 `min_segment_s = 0.0005`（第 53 行），比较 `length >= min_segment_s`（第 327 行，**无容差**） | 接口用**开关周期** `min_segment_cycles` | 冻结：对外暴露 `min_segment_cycles`，内部换算 `L_min = min_segment_cycles / f_sw`，并引入容差 ε（见第 5 节） |
| D4 | `start_sub_mode` | 未写入 `PARAMS`，仅 `evaluate()` 第 124 行 `params.get("start_sub_mode", "all3")` 兜底 | 设计稿设 `strict_start: bool`；本阶段要求**移除** `strict_start` | 冻结：`start_sub_mode` 固化为内部常量 `"all3"`，不再是参数 |
| D5 | 长趋势缺失处理 | v3 `trend_tuple()` 第 149–150 行：`index < span` 返回 `None`；`passed(None)` 返回 `None`；`complete_ok` 要求 `is True` ⇒ **不通过**（v1 相反：缺失当通过） | 冻结要求缺失时**不得视为通过** | ✅ v3/v4 已符合；冻结沿用，并在第 2 节显式规定 |
| D6 | 趋势/长趋势回看单位 | 代码中 `trend` span = `params["confirm"]`（**窗口数** 5），`long` span = `params["long_lookback"]`（**窗口数** 20）；因 `step_cycles=1`，窗口数 = 周期数 | 设计稿引入 `trend_lookback_cycles` / `long_lookback_cycles`（周期） | 冻结：接口用**周期**为单位，内部换算 `N = lookback_cycles / step_cycles`（必须整除，见第 2 节） |
| D7 | 结束确认时刻字段名 | v4 `detect_v4()` 中 `detection_confirmed_at = t1(confirm_idx)`（**用于段结束**） | 本冻结稿把 `detection_confirmed_at` 定义为**起始**确认时刻（`t1(A)`），结束用 `end_detection_confirmed_at` | **重命名**：`detection_confirmed_at` = 起始确认 `t1(A)`；`end_detection_confirmed_at` = 结束确认 `t1(confirm_idx)`。旧实验脚本的日志字段名不再沿用，避免混用 |
| D8 | 子窗口宽度来源 | `sub_metrics()` 按 `(t1−t0)/sub_count` 等分（默认 500 µs/5 = 100 µs = 2 个开关周期） | 设计稿写"每子窗 2 个开关周期" | 冻结补正：子窗**周期数 = window_cycles / subwindow_count**，仅在默认 10/5 时等于 2；参数联动必须校验整除 |
| D9 | 阈值配置 | `PARAMS` 用 **A 组**（1%/2%/5%） | 设计稿建议 B 组为可选 | 冻结：`threshold_profile` 双档，默认 `default`=A 组；B 组标为**实验候选**（见第 4 节） |
| D10 | `min_segment_cycles` 默认 | 代码等价于 10 周期（0.5 ms @20 kHz） | 设计稿列"待定" | 冻结：**候选 10，未冻结**（第 9 节待决） |

> 以上 D1/D2/D3/D4/D7/D8 属于**接口层面必须显式对齐**的项，正式实现若照抄实验脚本即为不符规范。

---

## 1. 时间字段定义与公式（冻结）

### 1.1 窗口网格（名义时间，**非采样点时间**）

```
dT = step_cycles / f_sw                    # 滑动步长（s）
W  = window_cycles / f_sw                  # 窗口长度（s）
t0(k) = data_start + k · dT                # 第 k 个窗口的名义起点（k = 0,1,2,…）
t1(k) = t0(k) + W                          # 第 k 个窗口的名义终点
窗口 k 的样本集合 = { i | t0(k) ≤ time[i] ≤ t1(k) }   # 双闭区间（与代码 window_metrics 一致）
```

**必须声明**：`t0/t1` 是**名义网格时刻**，不是原始采样点时刻；实际样本来自**不均匀**的 `Time` 数组，指标按真实时间梯形积分、并以**实际覆盖跨度** `time[hi]−time[lo]` 归一化。

### 1.2 起始相关字段（冻结）

设 `A_candidate` = 首个 `complete_ok = True` 的窗口索引；`A` = 接受窗口索引（满足 `run ≥ start_confirm` 且 `complete_ok`）；`A_ok` = 相邻判据连续成立的最早窗口索引。

| 字段 | 定义 | 类型 | 空值 | 来源 |
|---|---|---|---|---|
| `candidate_start` | `t0(A_candidate)` | float (s) | 无段时不存在 | v3 `candidate_idx` |
| `steady_start` | `max(t0(A − start_confirm), t0(A_ok), previous_valid_end)` = 经起始确认 + 边界修正后的起点 | float (s) | — | v3 `reported_steady_start` |
| `detected_at` | `t0(A)`（接受窗口**起点**） | float (s) | — | v3 第 277 行 |
| `detection_confirmed_at` | `t1(A)`（接受窗口**终点**；v1 曾用此值作为 `detected_at`） | float (s) | — | 本冻结稿定义（见 D7） |

### 1.3 结束相关字段（冻结）

设结束确认时 `first_bad` = 首个不兼容窗口索引，`confirm_idx = first_bad + end_confirm − 1`，`last_good = max(A, first_bad − 1)`。

| 字段 | 定义 | 类型 | 空值语义 | 来源 |
|---|---|---|---|---|
| `end_time` | `t1(last_good)`（**估计**的段结束边界） | float (s) \| None | **未确认结束时必须为 `None`** | v3 `end` |
| `end_detection_confirmed_at` | `t1(confirm_idx)`（算法真正能宣布结束的时刻） | float (s) \| None | 同上必须 `None` | v4 `detection_confirmed_at`（改名） |
| `end_confirmed` | 是否达到 `end_run ≥ end_confirm` | bool | — | v3 第 306 行 |

**未确认结束时的强制约束**：

```
end_time = None
end_detection_confirmed_at = None
end_confirmed = False
segment_duration_s = data_end − steady_start      （并置 duration_to_data_end = True）
```

**禁止**用 `data_end` 充当 `end_time`（v3/v4 内部曾用 `data_end` 参与 `length` 计算，属"区间长度"用途，**不得回填到 `end_time`**）。

### 1.4 时间差恒等式（修订稿口径，冻结）

```
t_end-confirmed − t_end-estimated = end_confirm · dT          （W 相消）
t_end-confirmed − t_actual_event  = end_confirm · dT + est_err，est_err ∈ (−dT, 0]
```

**禁止**把窗口长度 `W` 加到上述任何差值上（旧表述 `(ec−1)·dT + W` 已于 M15.2.2.1.6 删除）。

---

## 2. 周期参数与窗口索引转换（冻结）

```
N_trend = trend_lookback_cycles / step_cycles
N_long  = long_lookback_cycles  / step_cycles
```

规则（逐条冻结）：

| # | 规则 | 说明 |
|---|---|---|
| 1 | `N_trend`、`N_long` **必须是正整数** | 若 `lookback_cycles % step_cycles ≠ 0` ⇒ **参数错误**（返回明确文本），**不允许静默四舍五入** |
| 2 | 整除性要求 | `trend_lookback_cycles`、`long_lookback_cycles`、`min_segment_cycles`、`window_cycles` 均须能被 `step_cycles` 整除（`window_cycles` 还需被 `subwindow_count` 整除） |
| 3 | 比较窗口 | `trend` 比较 `k` 与 `k − N_trend`；`long` 比较 `k` 与 `k − N_long` |
| 4 | 历史窗口完整性 | 当 `k < N` 时，对应判据结果为 **`None`（不可判定）**；`complete_ok` 要求各判据**严格为 `True`** ⇒ 该窗口不能被接受 |
| 5 | 数据不足 | 若总窗口数 `< N_long + 1`，则**永远无法**满足 `long_ok` ⇒ `status = no_segment`，且报告须写明"数据不足以满足长趋势回看"（**不得**当作"不存在稳态"） |
| 6 | 缺失判据**不得**视为通过 | 冻结沿用 v3/v4 语义（D5），并明确禁止 v1 的 `long_ok=True` 兜底写法 |

默认值对应关系（`step_cycles = 1` 时窗口数 = 周期数）：

| 参数 | 默认（周期） | 内部 N（窗口） | 依据 |
|---|---|---|---|
| `trend_lookback_cycles` | **5** | 5 | 代码 `span = params["confirm"]`（v3 第 166 行）；等价于"与起始确认同长" |
| `long_lookback_cycles` | **20** | 20 | v4 O 算例 20/40/80 对比；真实数据 20↔6.15 ms、40↔7.15、80↔8.75 ms |

---

## 3. 参数分类（A/B/C/D）

### 3.1 A 类：正式用户可见参数（冻结）

| 参数 | 类型 | 单位 | 默认 | 取值范围 | 可空 | 非法时行为 | 实验依据 | 冻结 |
|---|---|---|---|---|---|---|---|---|
| `channel_index` | int | — | **0** | `0 ≤ x < 通道数` | 否 | 文本「通道索引无效。当前共有 N 个输出通道，有效索引为 0～N−1。」 | 与 `analyze_waveform` / `plot_waveform` 一致（0 基） | ✅ |
| `switching_frequency_hz` | float | Hz | **20000.0** | `> 0` 且有限 | 否 | 文本「switching_frequency_hz 必须为大于 0 的有限数值。」 | `analyze_waveform` 默认 20000.0；v1–v5 全部实验 | ✅ |
| `window_cycles` | int | 开关周期 | **10** | `≥ 2`，且 `≥ subwindow_count`（默认 5）、可被 `subwindow_count` 整除 | 否 | 文本指明约束 | v1–v5 全部实验；真实数据 S_pp 分离度 214× | ✅ |
| `step_cycles` | int | 开关周期 | **1** | `1 ≤ x ≤ window_cycles` | 否 | 文本指明约束 | 全部实验；决定 `t_end-confirmed−t_end-estimated = end_confirm·dT` 的分辨率 | ✅ |
| `start_confirm` | int | 窗口数 | **5** | `≥ 1` | 否 | 文本 | v1–v4 全部算例（A–T、M–T） | ✅ |
| `trend_lookback_cycles` | int | 开关周期 | **5** | `≥ 1` 且可被 `step_cycles` 整除 | 否 | 文本（不可整除 ⇒ 参数错误） | 代码 `span = confirm`（D6） | ✅（默认 5，可覆盖） |
| `long_lookback_cycles` | int | 开关周期 | **20** | `≥ 1` 且可被 `step_cycles` 整除 | 否 | 文本 | v4 O 算例；真实数据 20/40/80 对比 | ✅（默认 20，可覆盖） |
| `end_mode` | str | — | **`deviation+pp`** | `{deviation, step, step+sub, deviation+pp, deviation+rms+pp}` | 否 | 文本列出合法值 | v4 U/V/W 五模式对比 | ✅ |
| `end_confirm` | int | 窗口数 | **20** | `≥ 1` | 否 | 文本 | v4 exp2：ec=5/10 对 5–500 µs 扰动 20/20 误结束；ec=20 仅 1/20 | ✅（**须覆盖代码现值 5**，D2） |
| `threshold_profile` | str | — | **`default`** | `{default, strict}` | 否 | 文本 | v4 exp4（A/B 两组对比） | ✅ |
| `min_segment_cycles` | int | 开关周期 | **10（候选，未冻结）** | `≥ 1`（是否强制 `≥ window_cycles` 待决） | 否 | 文本 | 代码等价 0.5 ms；v5 E3 五例单元测试 | ⏳ **待定** |
| `verbose` | bool | — | **False** | `{True, False}` | 否 | — | 设计稿第 9 节第 7 项 | ✅（输出粒度待定） |

**已移除**：`strict_start`（本阶段要求删除）。子窗口判据固定为 `all3`（见 C 类）。

### 3.2 B 类：高级阈值参数（本阶段**不暴露**，理由如下）

| 参数组 | 是否暴露 | 理由 |
|---|---|---|
| 起始相邻阈值（`step_mean/rms/pp`） | ❌ 不暴露 | 12 个阈值若全部暴露，参数空间无法用现有数据标定；误配即产生无意义结果 |
| 趋势阈值（`trend_mean/rms/pp`） | ❌ 不暴露 | 同上；且 `trend` 与 `long` 是否分离**尚未冻结**（第 9 节） |
| 子窗口阈值（`sub_mean/rms/pp`） | ⚠️ 仅通过 `threshold_profile` 一次性切换（A/B 两组） | 两组都有实测依据（第 4 节）；单点覆盖会破坏组内平衡 |
| 结束偏离阈值（`deviation_threshold`） | ❌ 不暴露 | 与 `baseline_pp` 强相关（相对量），单独改动易与 `end_pp_threshold` 冲突 |
| 结束 pp/RMS 阈值 | ❌ 不暴露 | 同上；v4 显示这些阈值与 `end_confirm` 强耦合 |

> 若未来要开放，建议以"命名档位"（profile）而非裸阈值暴露，且每档必须有实测记录。

### 3.3 C 类：内部固定参数（含"候选"标注）

| 参数 | 值 | 状态 | 说明 |
|---|---|---|---|
| `subwindow_count` | **5** | **候选**（仅验证过 5） | 子窗周期数 = `window_cycles / 5`（默认 2）；改值会改变盲区边界（D8） |
| `start_sub_mode` | **`all3`** | 冻结（由 `strict_start` 移除后固化） | v4：all3 比 mean-only 多拦截 200 Hz/1 kHz 幅度调制 |
| `thr_sub_mean` | **1%**（A 组） / 1.18%（B 组） | A 组冻结为 default，B 组**实验候选** | 见第 4 节 |
| `thr_sub_rms` | **2%**（A）/ 1.14%（B） | 同上 | 同上 |
| `thr_sub_pp` | **5%**（A）/ 0.21%（B） | 同上 | 同上 |
| `thr_step_mean/rms/pp` | **1% / 1% / 5%** | **候选**（仅本模型标定） | 真实数据稳态段单步 0.074/0.069/0.046% |
| `thr_trend_mean/rms/pp` | **2% / 2% / 5%** | **候选** | 与 long 是否分离待决 |
| `thr_long_mean/rms/pp` | **2% / 2% / 5%（当前与 trend 共用）** | **待定**（无分离实验） | 第 9 节 |
| `thr_dev` | **20%**（×`baseline_pp`） | **候选** | v4 M/N/T 通过；对"纹波变化"无效 |
| `thr_dev_pp` | **30%**（×`baseline_pp`） | **候选** | v4 U 通过；与 `end_confirm` 强耦合 |
| `thr_dev_rms` | **20%**（×`baseline.rms`） | **候选** | 与 `deviation+pp` 在本组用例等价 |
| 浮点容差 `ε` | **1e−12 s** | **候选**（设计值，未实验验证） | 见第 5 节 |
| 边界修正规则 | `reported = max(raw, previous_valid_end)`；`raw` 原样保留；无效段不参与 `previous_end` 链 | 冻结 | v3/v4 实现 + v5 E3 五例验证 |

### 3.4 D 类：暂不支持（明确不在本工具范围内）

1. **多通道联合检测**（当前逐通道）
2. **自动识别开关频率**（`f_sw` 需用户给定）
3. **频谱检测 / 窄带能量**（10 kHz 与子窗口同周期的结构性盲区无法覆盖）
4. **自动合并相邻稳态段**（慢漂移拆出的多段保持分离）
5. **非整周期窗口**（`window_cycles` 必须是整数周期；子窗亦须整数周期）
6. **自动修改仿真参数**（不触碰 `MaxStep` / `TimeSpan` 等）
7. **自动重新运行仿真**（不调用 `simulate_model`）

---

## 4. 阈值配置冻结

### 4.1 两组候选（仅子窗口三指标）

| 组 | S_mean | S_rms | S_pp | 状态 |
|---|---|---|---|---|
| **A 组（`default`）** | **1%** | **2%** | **5%** | ✅ 冻结为默认档（v3/v4 全部算例跑通） |
| **B 组（`strict`）** | 1.18% | 1.14% | 0.21% | ⚠️ **实验候选**，未做正式验证 |

### 4.2 实测依据（真实数据 191 窗口，稳态区 68 / 过渡区 123）

| 阈值组 | 稳态误拒率 | 过渡区误接受率 | 依据 |
|---|---|---|---|
| A 组 | **0.00%（0/68）** | **6.50%（8/123）** | v4 exp4 |
| B 组 | **0.00%（0/68）** | **8.94%（11/123）** | v4 exp4（B 与"C=p99×2"等价） |

说明：B 组 mean 阈值放宽到 1.18%（>1%），故比 A 组多接受 3 个紧贴稳态起点的过渡窗口；**两组都不会把已验证稳态判为非稳态**。两组均只在当前模型（−3 A、pp≈3.1 A、20 kHz、10 ms）上统计，**不可外推**。

### 4.3 趋势阈值必须分组定义（冻结结构，值待定）

```
trend_mean_threshold / trend_rms_threshold / trend_pp_threshold   # 短趋势（N_trend）
long_mean_threshold  / long_rms_threshold  / long_pp_threshold    # 长趋势（N_long）
```

- **结构冻结**：两组必须**独立占用字段**（代码当前共用一组，属 D6 类待改项）；
- **数值状态**：短趋势 `2%/2%/5%` 有实验依据（v1–v4）；**长趋势是否取与短趋势相同的值，尚无分离实验** ⇒ 标为 **待定**，正式实现先取同值并在文档标注。

### 4.4 禁止事项

**不得**通过"把阈值写进代码默认值"来宣称已完成实验验证；任何阈值变更必须附带新的实测记录（数据 + 算例 + 误拒/误接受率）。

---

## 5. 最小有效段长度与浮点容差（冻结）

### 5.1 定义

```
L_min = min_segment_cycles / f_sw          # 单位：秒
段长度 L = (end_time if end_confirmed else data_end) − steady_start
无效判定：  L < L_min − ε        ⇒ valid = False（并给出 invalid_reason）
有效判定：  L ≥ L_min − ε        ⇒ valid = True
```

- **容差单位**：秒（与 `L`、`L_min` 同量纲）；`ε = 1e−12 s`（**候选值**）。
- **适用时间尺度**：`ε / dT = 1e−12 / 5e−5 = 2×10⁻⁸`；`ε / 数据跨度 = 1e−12 / 0.01 = 1×10⁻¹⁰` ⇒ 足够小，不会把明显不足的段判为有效。
- **与数据总跨度无关**：容差仅用于吸收浮点减法误差，**不随数据跨度缩放**（否则大数据量下会放宽判据）。
- **防止 ε 大于步长的自检（冻结要求）**：正式实现须断言
  `ε ≤ min(dT, L_min) × 1e−6`（默认参数下上界为 5×10⁻¹¹ s > 1×10⁻¹² s ✅），否则直接拒绝启动/报参数错误。
- **等于最小长度时：有效**（`L == L_min` ⇒ `L < L_min − ε` 为假）。

### 5.2 与现有代码的差异（行为变更，需签字确认）

代码现为 `length >= min_segment_s`（严格，无容差，v3 第 327 行）⇒ 因 `0.0055 − 0.0050 = 0.0004999999999999996 < 0.0005`，**恰好等于最小长度的段被判无效**（v5 E3 的 C2 案例）。
冻结后该案例 **变为有效**，属**预期行为变更**（唯一一处"结果会变"的地方，需在实现评审时明确确认）。

### 5.3 四个边界测试案例（仅设计，本阶段不运行）

设 `f_sw = 20000 Hz`、`min_segment_cycles = 10` ⇒ `L_min = 5.000000000000e−04 s`、`ε = 1e−12 s`。

| 案例 | 构造方式 | L 值 | `L < L_min − ε`？ | 期望判定 | 验证点 |
|---|---|---|---|---|---|
| **T1 恰好等于** | `steady_start = 0.0050`，`end = 0.0055`（浮点减法得 0.0004999999999999996） | ≈ `L_min` | 否（差 4e−19 ≪ ε） | **有效** | 容差吸收浮点误差（修复 C2） |
| **T2 小 0.5ε** | `end = steady_start + L_min − 0.5e−12` | `L_min − 5e−13` | 否 | **有效** | 容差内短差被吸收，判据不敏感于 0.5ε 级误差 |
| **T3 小 2ε** | `end = steady_start + L_min − 2e−12` | `L_min − 2e−12` | 是 | **无效** | 明确超出容差即判无效，容差不被滥用 |
| **T4 略大于** | `end = steady_start + L_min + 0.5e−12` | `L_min + 5e−13` | 否 | **有效** | 正常路径不受影响 |

> 测试实现建议：用**直接构造的段字典**调用第 7 层 `_finalize_segments()`（纯函数单元测试），不经仿真，断言 `valid` 与 `invalid_reason`。

---

## 6. 接口最终草案（冻结）

### 6.1 工具签名

```python
@mcp.tool()
def detect_steady_state(
    channel_index: int = 0,
    switching_frequency_hz: float = 20000.0,
    window_cycles: int = 10,
    step_cycles: int = 1,
    start_confirm: int = 5,
    trend_lookback_cycles: int = 5,
    long_lookback_cycles: int = 20,
    min_segment_cycles: int = 10,        # 候选值，冻结待决（见第 9 节）
    end_mode: str = "deviation+pp",
    end_confirm: int = 20,
    threshold_profile: str = "default",
    verbose: bool = False,
) -> str
```

**与上一版（设计稿）的差异**：
1. **删除 `strict_start`**（本阶段要求）；子窗口判据固化为内部 `all3`；
2. 新增显式 `trend_lookback_cycles`（原设计稿写作"= start_confirm"，现作为独立参数暴露，默认 5）；
3. `end_confirm` 默认从代码现值 5 **改为 20**（D2）；
4. `min_segment_cycles` 替代 `min_segment_s`（D3）。

### 6.2 约束（冻结）

| 约束 | 内容 |
|---|---|
| 数据来源 | 仅 `latest_simulation`（内存）；**不接受用户上传 Time/Values** |
| 不仿真 | 不调用 `simulate_model`、不做 PLECS RPC |
| 不改模型/数据 | 不调用 `plecs.set`；不修改 `latest_simulation`、不写任何文件 |
| 返回 | `-> str`（与 `analyze_waveform` / `list_simulation_runs` / `load_simulation_run` 一致） |
| 工具总数 | 由 **6 → 7**（需人工确认，见第 9 节第 8 项） |
| 异常 | 统一捕获转文本（`检测失败：<type>: <msg>`），不向客户端抛栈 |

---

## 7. 输出字段冻结草案

### 7.1 每个区间字段（12 项必备 + 4 项诊断）

| 字段 | 类型 | 单位 | 空值语义 | 定义 / 计算来源 |
|---|---|---|---|---|
| `segment_index` | int | — | — | 段序号，**0 基** |
| `candidate_start` | float | s | 无段时该段不存在 | `t0(A_candidate)`：首个 `complete_ok=True` 的窗口名义起点 |
| `steady_start` | float | s | — | 起始确认 + 边界修正后的起点（= 内部的 `reported_steady_start`） |
| `detected_at` | float | s | — | `t0(A)`：接受窗口**起点**（起始确认时刻） |
| `detection_confirmed_at` | float | s | — | `t1(A)`：接受窗口**终点**（与 `detected_at` 相差 W，**不可混用**） |
| `end_time` | float | s | **`None` = 未确认结束** | `t1(last_good)`：结束判据回溯的估计边界 |
| `end_detection_confirmed_at` | float | s | **`None` = 未确认结束** | `t1(confirm_idx)`：结束确认时刻；`= end_time + end_confirm·dT` |
| `end_confirmed` | bool | — | — | 是否达到 `end_run ≥ end_confirm` |
| `segment_duration_s` | float | s | — | `(end_time or data_end) − steady_start`；未确认结束时另给 `duration_to_data_end=True` |
| `baseline_mean` | float | 与通道同单位 | — | 接受窗口 `mean`（梯形积分） |
| `baseline_rms` | float | 同上 | — | 接受窗口 `rms` |
| `baseline_pp` | float | 同上 | — | 接受窗口 `pp` |
| `raw_steady_start`（诊断） | float | s | — | 未修正起点（= `t0(max(A_ok, A − start_confirm))`） |
| `boundary_adjusted`（诊断） | bool | — | — | 是否发生边界钳制 |
| `boundary_adjust_s`（诊断） | float | s | — | `steady_start − raw_steady_start`（≥0） |
| `window_indices`（诊断） | dict | — | — | `{start_idx, accept_idx, end_idx}`，便于逐窗口复核 |

**废弃字段**：`valid` / `invalid_reason` **不再挂在"有效段"上**——无效段统一放入顶层 `rejected_segments`（各自带 `valid=False` 与 `invalid_reason`），避免使用者把无效段当有效段。

### 7.2 整体结果字段（11 项必备）

| 字段 | 类型 | 空值语义 | 说明 |
|---|---|---|---|
| `model_name` | str | 可能为 `"unknown"` | 来自 `latest_simulation["model_name"]` |
| `channel_index` | int | — | 回显参数 |
| `source_kind` | str | `None` = 旧数据无来源标记 | `latest_simulation["source_kind"]`（如 `restore` / `simulate` / `load`） |
| `source_run_id` | str | `None` = 未记录 | `latest_simulation["source_run_id"]` |
| `data_point_count` | int | — | `len(time)` |
| `switching_frequency_hz` | float | — | 回显参数 |
| `parameters` | dict | — | 实际生效参数（含内部固定值与 `threshold_profile` 展开后的阈值） |
| `segment_count` | int | — | 有效段数量（**不含** `rejected_segments`） |
| `segments` | list[dict] | 空列表 | 7.1 结构，按时间升序 |
| `status` | str | — | `ok` / `no_data` / `no_warning`…（见第 8 节） |
| `warnings` | list[str] | 空列表 | 盲区提示、数据不足提示、边界修正提示、无效段提示 |

**补充字段（建议，非冻结）**：`window_count`、`dT_s`、`W_s`、`sampling_uniform`（bool）、`rejected_segments`。

---

## 8. 异常与边界处理（冻结）

### 8.1 数据/参数类（返回 `status` + 文本，不抛栈）

| # | 情形 | `status` | 处理 |
|---|---|---|---|
| 1 | 无仿真数据 | `no_data` | 「没有可分析的仿真数据，请先调用 simulate_model 或 load_simulation_run。」 |
| 2 | 通道越界 | `error` | 「通道索引无效。当前共有 N 个输出通道，有效索引为 0～N−1。」 |
| 3 | Time/Values 长度不一致 | `error` | 「数据长度不一致：时间序列 X 点，通道 Y 点。」 |
| 4 | 时间戳重复/倒序 | `error` | 「时间戳重复或倒序：… → …」（**禁止静默跳过**） |
| 5 | 采样非均匀 | `ok` | 正常计算（真实时间梯形积分）；`warnings` 加「非均匀采样，已按真实时间加权」 |
| 6 | 跨度 < 1 个窗口 | `no_segment` | 「数据跨度 X s 小于一个分析窗口 Y s。」 |
| 7 | 窗口数 ≤ `N_long` | `no_segment` | 「窗口数 N ≤ long_lookback 窗口数 M，长趋势判据不可判定（数据不足）。」 |
| 8 | 未检出稳态 | `no_segment` | 「未检测到满足判据的稳态区间。」+ 放宽建议 |
| 9 | 1 个区间 | `ok` | 正常 |
| 10 | 多区间 | `ok` | 全部输出 + 自动重叠检查 |
| 11 | 修正后过短 | `ok` | 段进入 `rejected_segments`，文本「已剔除 M 个无效短段」 |
| 12 | 修正后仍重叠 | `ok` | 视为内部缺陷：截断后者 + `warnings` 明确记录（不静默） |
| 13 | 末段未确认结束 | `ok` | `end_time=None`、`end_confirmed=False`、`duration_to_data_end=True` |
| 14 | 参数非法（0/负/NaN/∞/非整除/超范围） | `error` | 指明**参数名 + 约束**，例：「step_cycles 必须整除 window_cycles（当前 10 / 3 不可整除）。」 |
| 15 | 浮点边界（`t0`、`L_min`） | — | 冻结：`t0 = data_start + k·dT`；比较用 ε（第 5 节） |

### 8.2 参数校验清单（冻结，按顺序执行，首个失败即返回）

```
1. f_sw > 0 且有限
2. window_cycles ≥ 2；window_cycles ≥ subwindow_count(5)；window_cycles % subwindow_count == 0
3. 1 ≤ step_cycles ≤ window_cycles
4. start_confirm ≥ 1；end_confirm ≥ 1
5. trend_lookback_cycles ≥ step_cycles 且 % step_cycles == 0
6. long_lookback_cycles  ≥ step_cycles 且 % step_cycles == 0
7. min_segment_cycles   ≥ 1
8. end_mode ∈ 5 种合法值
9. threshold_profile ∈ {default, strict}
10. ε 自检：ε ≤ min(dT, L_min) × 1e−6
```

---

## 9. 尚未冻结的设计问题（需人工决策，本文档不代为决定）

| # | 问题 | 候选方案 | 现状 |
|---|---|---|---|
| 1 | **`min_segment_cycles` 最终默认值** | ①10（=1 个窗口，等价现有 0.5 ms，v5 E3 已测）；②≥ `window_cycles` 强制；③其他 | ⏳ 候选 10，**未冻结** |
| 2 | **趋势阈值是否分离**（`trend_*` vs `long_*`） | ①分离两组字段、默认同值；②保持共用一组（现状） | ⏳ 结构已冻结为"分离字段"，**数值待定** |
| 3 | **B 组阈值是否保留为可选配置** | ①保留 `threshold_profile="strict"`；②删除（只保留 A 组） | ⏳ B 组实测：稳态误拒 0%、过渡误接受 8.94%（vs A 6.50%），未做正式验证 |
| 4 | **结束偏离阈值最终口径** | ①相对 `baseline_pp`（现状，20%/30%）；②相对 `baseline_rms`；③绝对值（A 单位） | ⏳ 现状为候选；绝对口径未实验 |
| 5 | **短扰动消抖是否需要更复杂机制** | ①仅 `end_confirm=20`（现状，存在位置敏感性）；②提高 `end_confirm`；③新增"扰动持续时间/恢复"判据 | ⏳ ②③无实验支撑 |
| 6 | **`verbose` 输出粒度** | ①关闭；②输出全部窗口（191 行起）；③仅输出前 N 行 + 状态变化行 | ⏳ 默认关闭已冻结，粒度待定 |
| 7 | **`detected_at` 是否与 `detection_confirmed_at` 并存** | ①两者都保留（当前冻结稿方案）；②仅保留后者 | ✅ 冻结为"都保留"，但需你确认语义命名（D7 的重命名） |
| 8 | **MCP 工具数量 6 → 7 是否接受** | ①接受；②不新增工具，改为扩展 `analyze_waveform`（会破坏其现有返回格式） | ⏳ **需明确确认** |
| 9 | 位置敏感性是否需要缓解 | ①仅文档披露（建议）；②改判据 | ⏳ |
| 10 | `segment_duration_s` 在未确认结束时的口径 | ①到 `data_end` 并标 `duration_to_data_end=True`（当前冻结稿）；②置 `None` | ⏳ 建议 ①，需确认 |

---

## 10. 推荐的实现顺序（分批可回归，本阶段不实施）

| 批次 | 内容 | 验收 |
|---|---|---|
| P1 | 参数校验（第 8.2 节 10 条）+ 输入校验（时间严格递增等） | 12 个非法参数用例全部返回明确文本 |
| P2 | 窗口生成（`t0 = data_start + k·dT`）+ 指标计算 + 子窗口三指标 | 与 v3/v4 逐窗口比对：`mean/rms/pp/S_*` 差异 = 0（191 窗口） |
| P3 | 判据评估（含 `long_ok=None` 语义、`threshold_profile` 两档） | 与 v4 `evaluate()` 逐字段一致 |
| P4 | 起始识别 + 5 种 `end_mode` | 与 v4 `detect_v4()` 逐段一致；`end_confirm` 默认改 20 后需复跑 v4 的 A–T 算例确认 |
| P5 | `_finalize_segments()`（ε 容差 + `invalid_reason` + 边界钳制 + 重叠自检） | T1–T4 四例 + v5 E3 的 C1–C5；**C2 由无效变有效须单独签字** |
| P6 | 汇总 + MCP 包装（`-> str`） | 真实数据：`segment_count=1`、`steady_start=0.006150`、`detected_at=0.006400`、`detection_confirmed_at=0.006900`、`end_confirmed=False`、`end_time=None` |
| P7 | 盲区提示文案（第 8 节 warnings） | 人工审阅 |
| P8 | 文档更新（工具描述 + 参数说明 + 盲区声明） | 人工审阅 |

---

## 11. 本阶段保护核验（实测）

| 核验项 | 实测值 | 结论 |
|---|---|---|
| `server\mcp_server.py` | `F58C258776EBED0916CAFEABF75A6C052E69624567C8ACC6B2C2145266FBDF40` | ✅ 未修改 |
| v1 `m15_2_2_1_steady_detect.py` | `125F0A071A5DD557…` | ✅ 未修改 |
| v2 `m15_2_2_1_2_steady_v2.py` | `2C60C550BB9A354A…` | ✅ 未修改 |
| v3 `m15_2_2_1_3_steady_v3.py` | `E7883E2FF4BBBD47…` | ✅ 未修改 |
| v4 `m15_2_2_1_4_steady_v4.py` | `2850968209E75F1F…` | ✅ 未修改 |
| v5 `m15_2_2_1_5_audit_v4.py` | `84395AC251E32066…` | ✅ 未修改 |
| `m15_2_2_1_6_review.md` | `C6E6571AE4B216C7…` | ✅ 未修改 |
| `m15_2_2_2_1_interface_design.md` | `CAE2AEBF309D54D6…` | ✅ 未修改 |
| `results\latest_simulation.json` | `B26683E687D2D8D2A4403F762B5B7485…` | ✅ 未修改 |
| `results\runs\` / `results\waveforms\` | 1 个 JSON / 9 张 PNG | ✅ 未增删 |
| MCP 工具数量 | **6**（本阶段未新增） | ✅ |
| MCP Server 进程 | PID **25636** / 13:27:33 | ✅ 未重启 |
| PLECS RPC / 仿真 / `plecs.set` | 零调用 | ✅ |

> 本文件自身 SHA256 无法写入正文（自引用会改变哈希），在交付报告中给出。

---

## 12. 冻结范围小结

| 已冻结 | 内容 |
|---|---|
| 时间语义 | `t0(k)=data_start+k·dT`、`t1=t0+W`；起始 4 字段、结束 3 字段（含 `None` 语义）；`t_end-confirmed − t_end-estimated = end_confirm·dT`（W 不加） |
| 索引转换 | `N = lookback_cycles / step_cycles` 必须整除，否则参数错误；缺失判据 = `None`，不得当通过 |
| 参数分类 | A 类 12 项（含默认值/范围/错误行为）、B 类不暴露（理由）、C 类内部固定（多项标"候选"）、D 类 7 项不支持 |
| 阈值 | A 组为 `default`；B 组为实验候选；trend/long 阈值**结构分离、数值待定** |
| 最小段长 | `L_min = min_segment_cycles/f_sw`；无效判据 `L < L_min − ε`，ε=1e−12 s（候选）；T1–T4 四例 |
| 接口 | 12 参数签名（无 `strict_start`）、`-> str`、工具数 6→7（待确认） |
| 输出 | 每段 12+4 字段、整体 11 字段；未确认结束强制 `None` |

| 未冻结（第 9 节） | 内容 |
|---|---|
| 1–10 项 | `min_segment_cycles` 默认、长趋势阈值数值、B 组去留、结束偏离口径、消抖机制、`verbose` 粒度、字段命名确认、工具数 7、位置敏感性缓解、`segment_duration_s` 口径 |
