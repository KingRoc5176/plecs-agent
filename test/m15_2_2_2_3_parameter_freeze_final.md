# M15.2.2.2.3 `detect_steady_state` 参数与时间语义冻结稿（最终版，待人工审核）

> 本文件是 `test\m15_2_2_2_2_parameter_freeze.md`（SHA256 `6449CF6913F58A9CBFBB63A33980E591AD92A7770AEFBD2BA98E20D06E2C8178`）的**小范围修订版**。
> 本阶段仅读取代码与既有文档并新建本文件；**未修改任何脚本/正式实现/历史数据，未运行实验或仿真**。

---

## 1. 修订记录（本次相对 2.2 稿的 6 项修订 + 1 处逻辑冲突修正）

| # | 修订项 | 修订前（2.2 稿） | 修订后（本稿） | 依据 |
|---|---|---|---|---|
| R1 | **B 组阈值降级** | B 组命名 `strict`，作为 `threshold_profile` 的可选档 | 改名 **`experimental_B`**，**不进入正式接口**；`threshold_profile` **只接受 `default`** | B 组并非所有指标都更严（S_mean 1.18% > A 组 1%），且其过渡区误接受率 **8.94% > A 组 6.50%**，不能称为更优或"strict" |
| R2 | **`min_segment_cycles` 状态** | 候选 10，"待定" | 保留 **10 作为"暂定默认值，尚未正式冻结"**；接口签名中**标注为待冻结参数**，不得表述为已冻结 | 需补充验证（见 8.3） |
| R3 | **子窗口整除约束** | 已在 3.1 提及"可被 subwindow_count 整除"，但未进入参数校验清单 | 新增**严格约束** `window_cycles mod subwindow_count == 0`，不可整除 ⇒ **参数错误**（禁止浮点子窗口周期，禁止静默取整）；并补全 12 条基础校验（第 7 节） | `C_sub = window_cycles / subwindow_count` 必须是整数周期 |
| R4 | **`segment_duration_s` 统一定义** | 未确认结束时用 `data_end`，已确认结束时用 `end_time`，**同一字段两种含义** | 拆分：`segment_duration_s = end_time − steady_start`（**仅已确认结束**；未确认时按 `data_end − steady_start` 且必须配合 `end_confirmed=False` 解读）；新增独立字段 **`duration_to_data_end_s = data_end − steady_start`**（始终可算） | 消除"两种含义共用一字段"的歧义（**逻辑冲突修正**，见下） |
| R5 | **人工决策表** | 仅"未决事项"列表 | 新增**第 12 节"已决策事项表"**（10 项），原未决项保留在第 13 节 | 本阶段审核意见 |
| R6 | **接口签名状态** | 标题称"接口最终草案（冻结）" | 改为**"草案（含 1 个待冻结参数）"**，`threshold_profile` 只接受 `default`，`strict_start` 不存在 | 本阶段审核意见 |

**逻辑冲突修正说明（R4）**：2.2 稿中 `segment_duration_s` 在"已确认结束"时等于 `end_time − steady_start`，在"未确认结束"时等于 `data_end − steady_start`，**同一字段承载两种语义**。本稿将其拆为两字段并规定主语义为"稳态估计区间长度"。除此之外，2.2 稿的 D1–D10、时间公式、索引转换、A 组数据、四个边界案例、结束确认关系、输出结构、异常原则、风险说明、实现顺序**均原样保留，未做实质修改**。

---

## 2. D1–D10 代码差异（原样保留，未修改）

| # | 项目 | 代码事实（含行号） | 冻结规范 |
|---|---|---|---|
| D1 | 窗口网格生成 | v3 `build_windows()` 第 90–102 行：`start = t[0]`，循环内 `start += stride`（**浮点累加**） | 冻结采用 `t0(k) = data_start + k·dT`；累加误差量级 ≤1e−17 s（相对 dT 约 2e−13），不影响历史结果，正式实现须改用乘法形式 |
| D2 | `end_confirm` 默认值 | v3/v4 `PARAMS["end_confirm"] = 5`（第 51 行） | 冻结默认 **20**（v4 exp2 依据）；代码现值 5 仅属实验默认 |
| D3 | 最小段长度单位 | 代码为绝对时间 `min_segment_s = 0.0005`（第 53 行），比较 `length >= min_segment_s`（第 327 行，**无容差**） | 对外暴露 `min_segment_cycles`，内部 `L_min = min_segment_cycles / f_sw`，引入容差 ε |
| D4 | `start_sub_mode` | 未写入 `PARAMS`，仅 `evaluate()` 第 124 行 `params.get("start_sub_mode", "all3")` 兜底 | 固化为内部常量 `all3`；`strict_start` 不存在 |
| D5 | 长趋势缺失处理 | v3 `trend_tuple()` 第 149–150 行 `index < span` 返回 `None`；`passed(None)` 返回 `None`；`complete_ok` 要求 `is True` ⇒ **不通过**（v1 相反：缺失当通过） | 沿用 v3/v4 语义；**禁止** v1 的 `long_ok=True` 兜底 |
| D6 | 趋势/长趋势回看单位 | 代码 `trend` span = `params["confirm"]`（窗口数 5）、`long` span = `params["long_lookback"]`（窗口数 20）；`step_cycles=1` 时窗口数 = 周期数 | 接口用**周期**为单位，内部 `N = lookback_cycles / step_cycles` |
| D7 | 结束确认时刻字段名 | v4 `detect_v4()` 中 `detection_confirmed_at = t1(confirm_idx)`（用于**段结束**） | 重命名：`detection_confirmed_at = t1(A)`（**起始**确认）；结束用 `end_detection_confirmed_at = t1(confirm_idx)` |
| D8 | 子窗口宽度来源 | `sub_metrics()` 按 `(t1−t0)/sub_count` 等分（默认 500 µs/5 = 100 µs） | 子窗周期数 `C_sub = window_cycles / subwindow_count`（默认 2）；必须整除（R3） |
| D9 | 阈值配置 | `PARAMS` 用 **A 组**（1%/2%/5%） | A 组 `default` 为唯一正式档；B 组降级为 `experimental_B`（R1） |
| D10 | `min_segment_cycles` 默认 | 代码等价 10 周期（0.5 ms @20 kHz） | **暂定 10，未冻结**（R2） |

---

## 3. 时间语义（原样保留）

### 3.1 名义窗口网格（**非采样点时间**）

```
dT = step_cycles / f_sw                  # 滑动步长（s）
W  = window_cycles / f_sw                # 窗口长度（s）
t0(k) = data_start + k · dT              # 第 k 个窗口名义起点（k = 0,1,2,…）
t1(k) = t0(k) + W                        # 第 k 个窗口名义终点
窗口 k 的样本集合 = { i | t0(k) ≤ time[i] ≤ t1(k) }   # 双闭区间（与 window_metrics 一致）
```

`t0/t1` 是**名义网格时刻**，不是原始采样点时刻；实际样本来自**非均匀** Time 数组，指标按真实时间梯形积分、以**实际覆盖跨度** `time[hi]−time[lo]` 归一化。

### 3.2 起始相关字段

| 字段 | 定义 | 类型/单位 | 空值 |
|---|---|---|---|
| `candidate_start` | `t0(A_candidate)`（首个 `complete_ok=True` 窗口的起点） | float / s | 无段时不存在 |
| `steady_start` | `max(t0(A − start_confirm), t0(A_ok), previous_valid_end)` | float / s | — |
| `detected_at` | `t0(A)`（接受窗口**起点**） | float / s | — |
| `detection_confirmed_at` | `t1(A)`（接受窗口**终点**） | float / s | — |

### 3.3 结束相关字段

设 `first_bad` = 首个不兼容窗口索引，`confirm_idx = first_bad + end_confirm − 1`，`last_good = max(A, first_bad − 1)`。

| 字段 | 定义 | 类型/单位 | 未确认结束时 |
|---|---|---|---|
| `end_time` | `t1(last_good)`（估计的段结束边界） | float / s | **必须 `None`** |
| `end_detection_confirmed_at` | `t1(confirm_idx)`（能宣布结束的时刻） | float / s | **必须 `None`** |
| `end_confirmed` | 是否达到 `end_run ≥ end_confirm` | bool | **`False`** |

**禁止**用 `data_end` 写入 `end_time`（`data_end` 只可用于 `segment_duration_s` / `duration_to_data_end_s` 的计算，见第 10 节）。

### 3.4 时间差恒等式（保留）

```
t_end-confirmed − t_end-estimated = end_confirm · dT          （W 相消）
t_end-confirmed − t_actual_event  = end_confirm · dT + est_err，est_err ∈ (−dT, 0]
```

**禁止**把窗口长度 `W` 加到上述差值上。

---

## 4. 周期参数 → 窗口索引转换（原样保留，严格整除）

```
N_trend = trend_lookback_cycles / step_cycles
N_long  = long_lookback_cycles  / step_cycles
```

| # | 规则 |
|---|---|
| 1 | `N_trend`、`N_long` **必须是正整数**；不整除 ⇒ **参数错误**，不允许静默四舍五入 |
| 2 | 整除性要求：`trend_lookback_cycles`、`long_lookback_cycles`、`min_segment_cycles`、`window_cycles` 均须被 `step_cycles` 整除；`window_cycles` 还须被 `subwindow_count` 整除（R3） |
| 3 | `trend` 比较 `k` 与 `k − N_trend`；`long` 比较 `k` 与 `k − N_long` |
| 4 | `k < N` 时判据为 **`None`（不可判定）**；`complete_ok` 要求各判据**严格为 `True`** |
| 5 | 总窗口数 `< N_long + 1` ⇒ `status=no_segment`，且须写明"数据不足以满足长趋势回看"（**不得**表述为"不存在稳态"） |
| 6 | **缺失判据不得视为通过**（D5） |

| 参数 | 默认（周期） | 内部 N（窗口） | 依据 |
|---|---|---|---|
| `trend_lookback_cycles` | **5** | 5 | 代码 `span = confirm`；与起始确认同长 |
| `long_lookback_cycles` | **20** | 20 | v4 O 算例 20/40/80；真实数据 20↔6.15 ms、40↔7.15、80↔8.75 ms |

---

## 5. 参数分类（A/B/C/D，含 R1/R2 修订）

### 5.1 A 类：正式用户可见参数

| 参数 | 类型 | 单位 | 默认 | 取值范围 | 可空 | 非法时行为 | 实验依据 | 状态 |
|---|---|---|---|---|---|---|---|---|
| `channel_index` | int | — | **0** | `0 ≤ x < 通道数` | 否 | 文本「通道索引无效…」 | 与 `analyze_waveform`/`plot_waveform` 一致 | ✅ 冻结 |
| `switching_frequency_hz` | float | Hz | **20000.0** | `> 0` 且有限 | 否 | 文本指明约束 | `analyze_waveform` 默认；v1–v5 全部实验 | ✅ 冻结 |
| `window_cycles` | int | 开关周期 | **10** | 正整数，`≥ 2`，可被 `subwindow_count` 整除 | 否 | 文本 | v1–v5；真实数据 S_pp 分离度 214× | ✅ 冻结 |
| `step_cycles` | int | 开关周期 | **1** | 正整数，`1 ≤ x ≤ window_cycles` | 否 | 文本 | 全部实验 | ✅ 冻结 |
| `start_confirm` | int | 窗口数 | **5** | 正整数 `≥ 1` | 否 | 文本 | v1–v4 全部算例 | ✅ 冻结 |
| `trend_lookback_cycles` | int | 开关周期 | **5** | 正整数，可被 `step_cycles` 整除 | 否 | 文本 | 代码 `span = confirm`（D6） | ✅ 冻结 |
| `long_lookback_cycles` | int | 开关周期 | **20** | 正整数，可被 `step_cycles` 整除 | 否 | 文本 | v4 O 算例；真实数据 20/40/80 | ✅ 冻结 |
| `end_mode` | str | — | **`deviation+pp`** | `{deviation, step, step+sub, deviation+pp, deviation+rms+pp}` | 否 | 文本列出合法值 | v4 U/V/W 五模式对比 | ✅ 冻结（见 13 节第 3 项，暂保留） |
| `end_confirm` | int | 窗口数 | **20** | 正整数 `≥ 1` | 否 | 文本 | v4 exp2：ec=5/10 → 20/20 误结束；ec=20 → 1/20 | ✅ 冻结 |
| `threshold_profile` | str | — | **`default`** | **仅 `{default}`**（R1） | 否 | 文本「threshold_profile 当前仅支持 default」 | A 组实测 | ✅ 冻结（B 组不开放） |
| `min_segment_cycles` | int | 开关周期 | **10（暂定，未冻结）** | 正整数 `≥ 1` | 否 | 文本 | 代码等价 0.5 ms；v5 E3 五例 | ⏳ **R2：暂定默认值，尚未正式冻结** |
| `verbose` | bool | — | **False** | `{True, False}` | 否 | — | 仅影响诊断输出 | ✅ 冻结 |

**不存在**：`strict_start`（已移除，子窗口判据固定 `all3`）。

### 5.2 B 类：高级阈值（本阶段不暴露）

| 参数组 | 是否暴露 | 理由 |
|---|---|---|
| 起始相邻阈值（`step_mean/rms/pp`） | ❌ | 12 个阈值无法用现有数据标定；误配产生无意义结果 |
| 趋势阈值（`trend_*`） | ❌ | 同上；且长趋势数值待定（第 13 节） |
| 子窗口阈值（`sub_*`） | ❌（仅 `default` 一档） | **B 组已降级为实验记录**，不进入接口（R1） |
| 结束偏离阈值（`deviation_threshold`） | ❌ | 与 `baseline_pp` 强相关，单独改动易与 `end_pp_threshold` 冲突 |
| 结束 pp/RMS 阈值 | ❌ | 与 `end_confirm` 强耦合 |

### 5.3 C 类：内部固定参数

| 参数 | 值 | 状态 | 说明 |
|---|---|---|---|
| `subwindow_count` | **5** | **候选**（仅验证过 5） | `C_sub = window_cycles / 5`（默认 2 周期）；改值改变盲区边界 |
| `start_sub_mode` | **`all3`** | 冻结 | v4：all3 比 mean-only 多拦截 200 Hz / 1 kHz 幅度调制 |
| `thr_sub_mean/rms/pp` | **1% / 2% / 5%**（A 组） | 冻结为 `default` | 见第 6 节 |
| `thr_step_mean/rms/pp` | **1% / 1% / 5%** | 候选（仅本模型标定） | 真实数据稳态段单步 0.074/0.069/0.046% |
| `thr_trend_mean/rms/pp` | **2% / 2% / 5%** | 候选 | 与 long 是否同值：**数值待定** |
| `thr_long_mean/rms/pp` | **（结构独立，数值待定）** | **待定** | 代码当前与 trend 共用一组，属待改项（D6） |
| `thr_dev` | **20%**（×`baseline_pp`） | 候选 | 见 5.4 精确口径 |
| `thr_dev_pp` | **30%**（×`baseline_pp`） | 候选 | 同上 |
| `thr_dev_rms` | **20%**（×`baseline_rms`） | 候选 | 同上 |
| 浮点容差 `ε` | **1e−12 s** | 候选（未实验验证） | 见第 8 节 |
| 边界修正规则 | `reported = max(raw, previous_valid_end)`；`raw` 保留；无效段不参与 `previous_end` 链 | 冻结 | v3/v4 实现 + v5 E3 五例 |

### 5.4 `deviation+pp` 的**精确数学定义（以实验代码为准，逐项核对 v3 第 178–206 行）**

```python
baseline = 接受窗口 A 的 (mean, rms, pp)          # 单一窗口，不是段内平均
scale_pp = max(baseline.pp, 1e-12)
dev_mean = abs(window.mean - baseline.mean)
dev_pp   = abs(window.pp   - baseline.pp)

incompatible  ⇔  (dev_mean > thr_dev    * scale_pp)      # thr_dev    = 0.20
             或  (dev_pp   > thr_dev_pp * scale_pp)      # thr_dev_pp = 0.30
# 比较为严格 ">"，无 ε 容差
# 连续 incompatible 窗口数 ≥ end_confirm 时判定段结束
```

**必须标注的 3 个待确认点（不自行补造公式）**：
1. **基线口径**：`baseline` 仅取 `accept` 单窗口，**不是段内均值**；若段内存在缓慢基线漂移，判据会始终以接受时刻为参考 ⇒ 是否改为"段内滚动中位数"**待确认**；
2. **`baseline.pp = 0` 的边界**：此时 `scale_pp = 1e-12`，任何微小偏离都会立即触发不兼容 ⇒ 是否需要下限保护（如 `scale_pp = max(baseline.pp, |baseline.mean|, 1e-9)`）**待确认**；
3. **无 ε 容差**：`>` 为严格比较，未引入容差 ⇒ 与最小段长的 ε 规则（第 8 节）不同口径，**是否统一待确认**。

### 5.5 D 类：暂不支持（7 项，原样保留）

多通道联合检测；自动识别开关频率；频谱检测/窄带能量；自动合并相邻稳态段；非整周期窗口；自动修改仿真参数；自动重新运行仿真。

---

## 6. A/B 阈值配置（R1：B 组降级）

### 6.1 配置表

| 组 | S_mean | S_rms | S_pp | 名称 | 状态 |
|---|---|---|---|---|---|
| **A 组** | **1%** | **2%** | **5%** | `default` | ✅ **唯一正式配置** |
| **B 组** | 1.18% | 1.14% | 0.21% | **`experimental_B`** | ⚠️ **仅实验记录，不进入正式接口** |

### 6.2 A 组实测（保留原数据）

| 阈值组 | 稳态误拒率 | 过渡区误接受率 | 依据 |
|---|---|---|---|
| A 组（`default`） | **0.00%（0/68）** | **6.50%（8/123）** | v4 exp4（真实数据 191 窗口：稳态 68 / 过渡 123） |

### 6.3 B 组（`experimental_B`）记录与**不得使用的表述**

| 项目 | 值 |
|---|---|
| 实测稳态误拒率 | 0.00%（0/68） |
| 实测过渡区误接受率 | **8.94%（11/123）** ← **高于 A 组 6.50%** |
| 与"C = 稳态 p99×2"的关系 | 数值等价 |

**明确规定**：
1. B 组**不得**命名为 `strict`（其 `S_mean = 1.18% > A 组 1%`，**并非所有指标都更严格**）；
2. B 组**不得**被描述为"性能更优"（其过渡区误接受率更高）；
3. 正式接口 `threshold_profile` **只接受 `default`**；
4. 将来若要重新开放 B 组，**必须**有新的独立验证（新数据集 + 稳态误拒率/过渡误接受率 + 至少 2 个新算例），并在文档中登记。

### 6.4 趋势阈值分组（结构保留，数值待定）

```
trend_mean_threshold / trend_rms_threshold / trend_pp_threshold   # 短趋势（N_trend）
long_mean_threshold  / long_rms_threshold  / long_pp_threshold    # 长趋势（N_long）
```
短趋势 `2%/2%/5%` 有实验依据；**长趋势数值待定**（无分离实验）。**不得**通过"写入代码默认值"宣称已验证。

---

## 7. 参数校验规则（R3 强化，冻结）

### 7.1 校验清单（按顺序执行，**首个失败即返回，不开始检测**）

| # | 检查 | 约束 | 错误文本示例 |
|---|---|---|---|
| 1 | `channel_index` | **非负整数**，且 `0 ≤ x < len(values)` | 「channel_index 必须为非负整数且小于通道数 N（当前 N=1）。」 |
| 2 | `switching_frequency_hz` | **`> 0` 且有限**（非 NaN/∞） | 「switching_frequency_hz 必须为大于 0 的有限数值。」 |
| 3 | `window_cycles` | **正整数**，且 `≥ 2` | 「window_cycles 必须为 ≥ 2 的正整数。」 |
| 4 | `step_cycles` | **正整数**，且 `1 ≤ x ≤ window_cycles` | 「step_cycles 必须为 1～window_cycles 的正整数。」 |
| 5 | `start_confirm` | **正整数** `≥ 1` | 「start_confirm 必须为 ≥ 1 的正整数。」 |
| 6 | `end_confirm` | **正整数** `≥ 1` | 「end_confirm 必须为 ≥ 1 的正整数。」 |
| 7 | `subwindow_count`（内部常量，仍校验） | **正整数** `≥ 2` | 「subwindow_count 必须为 ≥ 2 的正整数。」 |
| 8 | **子窗口整除（新增，R3）** | `window_cycles mod subwindow_count == 0` | 「window_cycles(10) 必须能被 subwindow_count(5) 整除；当前不可整除，且不允许浮点子窗口周期或静默取整。」 |
| 9 | `trend_lookback_cycles` | **正整数**，且 **能被 `step_cycles` 整除** | 「trend_lookback_cycles 必须为能被 step_cycles 整除的正整数。」 |
| 10 | `long_lookback_cycles` | **正整数**，且 **能被 `step_cycles` 整除** | 同上（替换参数名） |
| 11 | `end_mode` | 仅接受 **5 个已定义枚举值** | 「end_mode 非法：'xxx'。合法值为：deviation / step / step+sub / deviation+pp / deviation+rms+pp。」 |
| 12 | `threshold_profile` | **只接受 `default`**（R1） | 「threshold_profile 当前仅支持 default（B 组 'experimental_B' 不开放）。」 |
| 13 | `min_segment_cycles` | 正整数 `≥ 1` | 「min_segment_cycles 必须为 ≥ 1 的正整数。」 |
| 14 | `verbose` | bool | 「verbose 必须为布尔值。」 |
| 15 | 时间数组 | 严格递增、有限、与 values 等长 | 「时间戳重复或倒序：… → …」 |
| 16 | ε 自检 | `ε ≤ min(dT, L_min) × 1e−6` | 「内部容差 ε 与步长量级不匹配（ε=…, dT=…, L_min=…）」 |

### 7.2 错误处理方式（冻结）

- **立即返回**清晰文本（含**参数名 + 实际值 + 约束**），**不进入任何窗口计算**；
- **不修改** `latest_simulation`、不写文件、不打印到 stderr（统一走返回文本）；
- 返回前缀统一为 **`参数错误：`**（区别于 `检测失败：`，后者用于运行期异常）；
- 校验顺序固定（上表 1→16），保证同一非法输入每次得到**相同**错误文本。

---

## 8. 最小有效段长度与浮点容差（保留，含 R2 待冻结说明）

### 8.1 定义

```
L_min = min_segment_cycles / f_sw           # 秒
无效判定：L < L_min − ε   ⇒ valid = False（给出 invalid_reason）
有效判定：L ≥ L_min − ε   ⇒ valid = True
ε = 1e−12 s（候选值）
```

- 容差单位：**秒**；`ε/dT = 2e−8`、`ε/数据跨度 = 1e−10`；**不随数据跨度缩放**；
- 自检：`ε ≤ min(dT, L_min) × 1e−6`（默认参数下上界 5e−11 s > 1e−12 s ✅）；
- **等于最小长度时有效**。

### 8.2 四个边界测试案例（保留，仅设计）

`f_sw = 20000 Hz`、`min_segment_cycles = 10` ⇒ `L_min = 5.000000000000e−04 s`。

| 案例 | L 值 | `L < L_min − ε`？ | 期望判定 |
|---|---|---|---|
| T1 恰好等于（浮点得 0.0004999999999999996） | ≈ `L_min` | 否（差 4e−19 ≪ ε） | **有效**（修复 v5 C2） |
| T2 小 0.5ε | `L_min − 5e−13` | 否 | **有效** |
| T3 小 2ε | `L_min − 2e−12` | 是 | **无效** |
| T4 略大于 | `L_min + 5e−13` | 否 | **有效** |

> 唯一"结果会变"的地方：v5 E3 的 **C2**（恰好 0.5 ms）由无效→有效，需实现评审单独签字。

### 8.3 R2：`min_segment_cycles = 10` 属**暂定默认值，尚未正式冻结**

**最终冻结前必须补充的验证依据**：

| # | 需要补充的证据 | 目的 |
|---|---|---|
| V1 | 在真实数据上用 `min_segment_cycles ∈ {5, 10, 20, 40}` 扫描，统计**段数**与**被剔除段数** | 判断 10 是否会误剔真实短稳态、或放过碎片段 |
| V2 | 与 `window_cycles` 的耦合关系：`window_cycles ∈ {10, 20}` 时同比例调整 `min_segment_cycles` | 确认是否需要"≥ 1 个窗口"的硬约束 |
| V3 | 慢漂移算例（v4 O，40 A/s）在 4 个取值下的段数与边界修正次数 | 验证不因最小段长变化而改变分段行为 |
| V4 | ε=1e−12 s 的 T1–T4 实测（当前仅解析推导，未运行） | 确认容差规则有效且不掩盖真实短段 |

> 在此之前，**接口签名中 `min_segment_cycles` 必须标注"暂定/未冻结"**，不得表述为已冻结默认参数。

---

## 9. 正式接口草案（含 1 个待冻结参数）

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
    min_segment_cycles: int = 10,        # ⏳ 暂定默认值，尚未正式冻结（见 8.3）
    end_mode: str = "deviation+pp",
    end_confirm: int = 20,
    threshold_profile: str = "default",  # 仅接受 default
    verbose: bool = False,
) -> str
```

### 9.1 签名状态

| 项目 | 状态 |
|---|---|
| `strict_start` | **不存在**（子窗口判据固定 `all3`） |
| `threshold_profile` | 仅接受 `default`（B 组为 `experimental_B`，不开放） |
| `min_segment_cycles` | **待冻结参数**（暂定 10） |
| 其余 10 个参数 | 已冻结（第 5.1 节） |
| 签名整体 | **"草案，含 1 个待冻结参数"，不宣称已完全冻结** |
| 返回 | `-> str`（与 `analyze_waveform` / `list_simulation_runs` / `load_simulation_run` 一致） |
| MCP 工具数 | **6 → 7**，记为**已接受的架构决策**（第 12 节） |

### 9.2 约束（保留）

数据仅来自 `latest_simulation`；不接受用户上传 Time/Values；不仿真、不调 PLECS RPC、不调 `plecs.set`、不改模型/仿真结果、不写文件；异常统一转文本。

---

## 10. 输出字段（含 R4 统一口径）

### 10.1 每个区间字段

| 字段 | 类型 | 单位 | 空值语义 | 定义 |
|---|---|---|---|---|
| `segment_index` | int | — | — | 段序号，**0 基** |
| `candidate_start` | float | s | 无段时不存在 | `t0(A_candidate)` |
| `steady_start` | float | s | — | 起始确认 + 边界修正后的起点 |
| `detected_at` | float | s | — | `t0(A)`（接受窗口**起点**） |
| `detection_confirmed_at` | float | s | — | `t1(A)`（接受窗口**终点**，与上者相差 W） |
| `end_time` | float | s | **`None` = 未确认结束** | `t1(last_good)` |
| `end_detection_confirmed_at` | float | s | **`None` = 未确认结束** | `t1(confirm_idx)` = `end_time + end_confirm·dT` |
| `end_confirmed` | bool | — | — | 是否达到 `end_run ≥ end_confirm` |
| **`segment_duration_s`** | float | s | — | **R4 统一定义**：<br>• 已确认结束：`end_time − steady_start`（**稳态估计区间长度**）<br>• 未确认结束：`data_end − steady_start`（此时必须 `end_confirmed=False`，表示"当前数据内可观察到的持续时间"） |
| **`duration_to_data_end_s`** | float | s | — | **R4 新增独立字段**：`data_end − steady_start`（**始终可算**，与 `end_confirmed` 无关） |
| `baseline_mean` / `baseline_rms` / `baseline_pp` | float | 与通道同单位 | — | 接受窗口 A 的窗口指标（梯形积分） |
| `raw_steady_start`（诊断） | float | s | — | `t0(max(A_ok, A − start_confirm))` |
| `boundary_adjusted` / `boundary_adjust_s`（诊断） | bool / float | — / s | — | 是否钳制 / `steady_start − raw_steady_start`（≥0） |
| `window_indices`（诊断） | dict | — | — | `{start_idx, accept_idx, end_idx}` |

**R4 明确禁止**：
- 不得把 `data_end` 写入 `end_time`；
- 不得用 `segment_duration_s` 同时表达"稳态长度"和"到数据末尾时长"——后者一律读 `duration_to_data_end_s`。

**无效段**：不进入 `segments`，统一放入顶层 `rejected_segments`（含 `valid=False` 与 `invalid_reason`）。

### 10.2 整体结果字段

| 字段 | 类型 | 空值语义 |
|---|---|---|
| `model_name` | str | 可能 `"unknown"` |
| `channel_index` | int | — |
| `source_kind` | str | `None` = 旧数据无来源标记 |
| `source_run_id` | str | `None` = 未记录 |
| `data_point_count` | int | — |
| `switching_frequency_hz` | float | — |
| `parameters` | dict | 实际生效参数（含内部固定值；`min_segment_cycles` 附 `"frozen": false` 标记） |
| `segment_count` | int | 有效段数量（不含 `rejected_segments`） |
| `segments` | list | 空列表 |
| `status` | str | `ok` / `no_data` / `no_segment` / `error` |
| `warnings` | list[str] | 空列表 |

（建议附加：`window_count`、`dT_s`、`W_s`、`sampling_uniform`、`rejected_segments`）

---

## 11. 异常与边界处理（保留原则 + 前缀区分）

| # | 情形 | `status` | 处理 / 文本前缀 |
|---|---|---|---|
| 1 | 无仿真数据 | `no_data` | 「没有可分析的仿真数据，请先调用 simulate_model 或 load_simulation_run。」 |
| 2 | 通道越界 | `参数错误：` | 「通道索引无效。当前共有 N 个输出通道，有效索引为 0～N−1。」 |
| 3 | Time/Values 长度不一致 | `参数错误：` | 「数据长度不一致：时间序列 X 点，通道 Y 点。」 |
| 4 | 时间戳重复/倒序 | `参数错误：` | 「时间戳重复或倒序：… → …」（**禁止静默跳过**） |
| 5 | 采样非均匀 | `ok` | 正常计算；`warnings` 加「非均匀采样，已按真实时间加权」 |
| 6 | 跨度 < 1 窗口 | `no_segment` | 「数据跨度 X s 小于一个分析窗口 Y s。」 |
| 7 | 窗口数 ≤ `N_long` | `no_segment` | 「窗口数 N ≤ long_lookback 窗口数 M，长趋势判据不可判定（数据不足）。」 |
| 8 | 未检出稳态 | `no_segment` | 「未检测到满足判据的稳态区间。」+ 放宽建议 |
| 9 | 1 个区间 | `ok` | 正常 |
| 10 | 多区间 | `ok` | 全部输出 + 自动重叠检查 |
| 11 | 修正后过短 | `ok` | 进入 `rejected_segments`，文本「已剔除 M 个无效短段」 |
| 12 | 修正后仍重叠 | `ok` | 内部缺陷：截断后者 + `warnings` 明确记录（不静默） |
| 13 | 末段未确认结束 | `ok` | `end_time=None`、`end_detection_confirmed_at=None`、`end_confirmed=False`、`duration_to_data_end_s` 有效 |
| 14 | 参数非法 | `参数错误：` | 见第 7 节 16 条校验 |
| 15 | 运行期异常 | `检测失败：` | `<type>: <msg>`，**不向客户端抛栈** |

---

## 12. 已决策事项（人工决策，本稿据此固化）

| 项目 | 决策 |
|---|---|
| **最小段长度** | **10 周期为暂定候选，未冻结**（见 8.3，需 V1–V4 补充验证） |
| **长趋势阈值** | **结构分离**（`long_*` 独立字段），**数值待定** |
| **B 组阈值** | **仅保留实验配置（`experimental_B`），不进入正式接口**；`threshold_profile` 只接受 `default` |
| **结束模式** | **暂保留 `deviation+pp`** |
| **短扰动消抖** | **暂不增加机制**，保留位置敏感性风险（500 µs 扰动 `inc∈{19,20}`） |
| **`verbose`** | **默认 False**，只影响诊断输出，**不改变检测结果** |
| **起始时间字段** | **保留 `detected_at` 与 `detection_confirmed_at`**（两者相差 W，不可混用） |
| **MCP 工具数量** | **接受从 6 增加到 7**（已记录的架构决策） |
| **位置敏感性** | **暂不优化**，后续验证 |
| **未确认结束的 duration** | **`data_end − steady_start`**，且必须配合新增字段 `duration_to_data_end_s`（R4） |

### 12.1 结束模式五种的代码定义（以实验代码为准，便于实现核对）

`incompatible(window, baseline, params)`，`scale_pp = max(baseline.pp, 1e-12)`（v3 第 178–206 行）：

| end_mode | 不兼容条件 |
|---|---|
| `step` | `window.step_ok is not True` |
| `step+sub` | `step_ok is not True` **或** `window.sub_ok` 为假 |
| `deviation` | `|mean − baseline.mean| > thr_dev(0.20) × scale_pp` |
| **`deviation+pp`（保留）** | 上式 **或** `|pp − baseline.pp| > thr_dev_pp(0.30) × scale_pp` |
| `deviation+rms+pp` | 上式 **或** `|rms − baseline.rms| > thr_dev_rms(0.20) × max(baseline.rms, 1e-12)` |

> 三种 `deviation*` 均为**严格 `>`**、**无 ε 容差**、基线为**接受窗口单点值**；其"基线口径""`baseline.pp=0` 边界""是否引入容差"三点标为**待确认**（见 5.4），本稿不自行补造公式。

---

## 13. 未决事项（仍需人工决策，本文档不代为决定）

| # | 未决项 | 现状 / 阻塞原因 | 需要的输入 |
|---|---|---|---|
| U1 | **长趋势阈值具体数值** | 结构已分离，数值待定（无分离实验） | 需 `long_*` 独立扫描实验（不同 lookback × 阈值） |
| U2 | 结束偏离阈值的**基线口径** | 现为"接受窗口单点值"，段内漂移时会失准 | 需对比"单点基线 vs 段内滚动中位数"实验 |
| U3 | `baseline.pp = 0` 的**下限保护** | 现为 `scale_pp = 1e-12`，纯直流工况会过度敏感 | 需构造 pp=0 算例验证 |
| U4 | 结束判据是否引入 **ε 容差** | 现为严格 `>`，与最小段长的 ε 口径不一致 | 需一致性评审 |
| U5 | 短扰动消抖是否升级 | 现仅靠 `end_confirm=20`，存在位置敏感性 | 需新实验（提高 ec / 恢复判据） |
| U6 | `verbose` 输出粒度 | 默认关闭已冻结，粒度未定（全部窗口 / 前 N 行 / 仅状态变化行） | 需人工选择 |
| U7 | 位置敏感性是否优化 | 暂不优化 | 需新实验 |
| U8 | `min_segment_cycles` 最终值 | 暂定 10 | 需 V1–V4（8.3） |
| U9 | B 组是否将来重开 | 现不开放 | 需新的独立验证数据 |

---

## 14. 实现前检查清单（Pre-Implementation Checklist）

| # | 检查项 | 通过条件 |
|---|---|---|
| 1 | D1–D10 十项差异是否全部在实现中落实 | 逐项代码审查签字（尤其 D1 乘法网格、D2 `end_confirm=20`、D3 周期单位、D7 字段重命名） |
| 2 | 参数校验 16 条是否按**固定顺序**实现 | 非法参数用例逐条返回预期文本，且**不进入**窗口计算 |
| 3 | 子窗口整除是否强制（R3） | `window_cycles=10, subwindow_count=5` ✔；构造 `window_cycles=7` 必须报参数错误 |
| 4 | `threshold_profile` 是否只接受 `default`（R1） | 传入 `experimental_B` 必须报参数错误 |
| 5 | `strict_start` 是否确认不存在 | 函数签名与 schema 中均无该参数 |
| 6 | 时间字段 7 项口径是否与第 3/10 节一致 | 真实数据端到端：`steady_start=0.006150`、`detected_at=0.006400`、`detection_confirmed_at=0.006900`、`end_confirmed=False`、`end_time=None`、`duration_to_data_end_s=0.003850` |
| 7 | `segment_duration_s` 是否只表达稳态长度（R4） | 未确认结束时其值 = `duration_to_data_end_s`，且文本明确标注"至数据末尾" |
| 8 | ε 容差与 T1–T4 是否通过 | 四例判定与第 8.2 节表完全一致；C2 变更已签字 |
| 9 | `min_segment_cycles` 是否标注"未冻结" | 工具 docstring + 返回 `parameters` 中带 `frozen: false` |
| 10 | 与 v4/v5 回归是否一致 | P2–P4 逐字段/逐段比对差异 = 0（除 C2 容差修正） |
| 11 | 盲区提示是否随结果输出 | `warnings` 至少包含：位置敏感性、10 kHz 子窗同周期盲区、阈值仅本模型标定 |
| 12 | 是否未触碰 PLECS/文件 | 无 `plecs.*` 调用、无文件写入、不修改 `latest_simulation` |

---

## 15. 本阶段保护核验（实测）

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
| **原冻结稿** `m15_2_2_2_2_parameter_freeze.md` | `6449CF6913F58A9CB…`（完整见交付报告） | ✅ 未覆盖、未修改 |
| `results\latest_simulation.json` | `B26683E687D2D8D2A4403F762B5B7485…` | ✅ 未修改 |
| `results\runs\` / `results\waveforms\` | 1 个 JSON / 9 张 PNG | ✅ 未增删 |
| MCP 工具数量 | **6**（本阶段未新增） | ✅ |
| MCP Server 进程 | PID **25636** / 13:27:33 | ✅ 未重启 |
| PLECS RPC / 仿真 / `plecs.set` | 零调用 | ✅ |
| 文件删除/覆盖 | 无；本轮**仅新增本文件** | ✅ |

> 本文件自身 SHA256 无法写入正文（自引用会改变哈希），在交付报告中给出。

---

## 16. 一页速览（供实现阶段对照）

| 维度 | 冻结内容 |
|---|---|
| 时间 | `t0(k)=data_start+k·dT`、`t1=t0+W`；7 个时间字段（起始 4 + 结束 3）；`t_end-confirmed − t_end-estimated = end_confirm·dT` |
| 索引 | `N=lookback_cycles/step_cycles` 必须整除；缺失判据 = `None`（不通过） |
| 参数 | A 类 12 项（1 项待冻结）；B 类不暴露；C 类内部固定（多项"候选"）；D 类 7 项不支持 |
| 阈值 | **仅 A 组 `default`（1%/2%/5%）**；`experimental_B` 不开放；trend/long 结构分离、long 数值待定 |
| 段长 | `L_min=min_segment_cycles/f_sw`；`L < L_min − ε` 为无效；ε=1e−12 s（候选）；T1–T4 |
| 接口 | 12 参数、`-> str`、`threshold_profile` 仅 `default`、无 `strict_start`、工具数 6→7（已接受） |
| 输出 | 每段 12 必备 + 4 诊断；整体 11 必备；`segment_duration_s` 与 `duration_to_data_end_s` 分离 |
| 未决 | U1–U9（第 13 节）+ `deviation+pp` 三个待确认点（5.4） |
