# M15.2.2.2.4 v5：稳态检测接口与算法规范候选稿

> **文档状态：接口与算法规范候选稿（v5），待人工审核。未冻结，未授权实现。**
>
> 所属里程碑：M15.2.2.2.4　｜　版本：**v5**　｜　文件名：沿用旧文件名（与 v4/v3 实体同一路径）
>
> 本文档是本里程碑的**唯一接口契约正文**。与 `test\m15_2_2_2_3_parameter_freeze_final.md`（下称 **2.2.3**）共同构成**联合冻结依据**（D6）；但本文档不再以"沿用旧文档"为由省略任何核心内容，凡实现所需的定义均在本文件内给出。
>
> **重要声明：本文档不构成代码实现授权。** 未经人工明确批准，不得修改正式 MCP Server、不得新增第 7 个 MCP Tool、不得修改历史实验脚本或仿真结果、不得运行 PLECS 仿真。

---

# 1. 文档元信息与修订记录

## 1.1 版本信息与依据清单

| 项目 | 值 |
|---|---|
| 文档标题 | M15.2.2.2.4 v5：稳态检测接口与算法规范候选稿 |
| 版本号 | **v5**（v4 实体的修订版；v4 实体已在本轮被本文件覆盖，其指纹见下） |
| 文档状态 | **候选稿：未冻结、未授权实现、未授权新增 Tool** |
| 冻结依据 | **v5（本文件）+ 2.2.3 联合体**（D6）；联合体成立的前提是本文档 §4–§10 与 2.2.3 无未登记冲突 |
| 上游依据 A（接口） | `test\m15_2_2_2_1_interface_design.md`，36,026 B / 379 行 / SHA256 `CAE2AEBF309D54D6CF16B04D173B96F911F2308CD9EBE3607A07EAD375639754` |
| 上游依据 B（参数冻结） | `test\m15_2_2_2_2_parameter_freeze.md`，32,092 B / SHA256 `6449CF6913F58A9CBFBB63A33980E591AD92A7770AEFBD2BA98E20D06E2C8178` |
| 上游依据 C（参数与时间语义最终版） | `test\m15_2_2_2_3_parameter_freeze_final.md`，34,995 B / SHA256 `51AFF4E6FA57F8799326B2B56DBCDEBA3A5305B8E3DAD4C173C242A05DC9A5AB` |
| 代码依据 1（v3 算法） | `test\m15_2_2_1_3_steady_v3.py`，24,616 B / SHA256 `E7883E2FF4BBBD4765849902933A528C0C25080EED941D2BDC5AE25E04881E24` |
| 代码依据 2（v4 实验） | `test\m15_2_2_1_4_steady_v4.py`，21,743 B / SHA256 `2850968209E75F1F6EB01ACA572019B60BDF63B2E15E64C7B7A83B9BC180B077` |
| 服务端依据 | `server\mcp_server.py`，46,563 B / SHA256 `F58C258776EBED0916CAFEABF75A6C052E69624567C8ACC6B2C2145266FBDF40`，现有 **6** 个 MCP Tool |
| 实验依据 1 | `test\m15_2_2_1_6_review.md`，SHA256 `C6E6571AE4B216C7…`（时间差公式与位置敏感性两处修订） |
| 实验依据 2 | `test\m15_2_2_1_5_audit_v4.py`，14,494 B / SHA256 `84395AC251E32066295AABBD88BB7AA3FD4270C7E0D4CD1E3250001E628D0C1E`（exp1–exp4 原始输出） |
| 真实数据依据 | `results\latest_simulation.json`，234,025 B / SHA256 `B26683E687D2D8D2A4403F762B5B74857C000F01699F0830F11087EA0708F213`，`run_20261104_220410_30dec9` |
| 本文件被修订的前一实体（v4） | 1,650 行 / 38,428 B / SHA256 `624DB63EAFA6F42A44F755BE085C3E3621F7804C8D9A4D0D0E3A304F5246570D`（2026-11-05 16:11:16） |
| 本版修订依据 | 用户人工决策 **D1–D7**（§1.2），不接受其他解释 |
| 本轮产出 | 仅本文件；未新增/删除/移动/重命名任何文件 |

> v3 实体（1,527 行 / 138,799 B / SHA256 `08596B17…018B15`）**在磁盘上已不存在**，且无备份、无 git 版本库（`git status` 报 `not a git repository`）。因此本轮无法做 v3→v5 的逐字比对，修订依据只取 2.2.1 / 2.2.2 / 2.2.3 + 代码事实 + D1–D7。该项风险登记见 §18.3。

## 1.2 D1–D7 人工决策落实情况

| 决策 | 内容 | 落实位置 | 落实方式 | 是否引入新冲突 |
|---|---|---|---|---|
| **D1** | 未确认段的 `segment_duration_s` 取 `data_end − steady_start`；同时保留 `duration_to_data_end_s = data_end − steady_start`；明确说明后者表示截至数据末端的观测长度，未确认结束时**不代表**已确认的稳态持续时间；并记录这是对旧版未决项的**人工裁定** | §9.4、§10.2、§13.3（D1 决策行）、§17-C1 | 覆盖 v4 §12.3（v4 曾规定未确认时为 `None`） | 否（但**必须**同步视为对 2.2.2 §9-10 未决项的关闭，见 §17-C1） |
| **D2-C3** | 趋势回看采用 **j 空间**（`windows[j − N_trend]`）作为**候选方案**，最终仍由 **U13** 决定；不得写成冻结结论；必须区分「代码事实 / 本次选定候选 / U13 最终决策」，并登记与 2.2.3 §4 规则 3（k 空间）的冲突 | §6.8、§6.9、§13.1-U13、§17-C3 | 三层表述并列，不静默覆盖 | **是**（与 2.2.3 已冻结口径冲突，已登记为 C3，需 D2 授权） |
| **D2-C4** | `last_good` 保留 v4 方向（按 `end_mode` 兼容性**向前搜索**，而非无条件 `first_bad − 1`），交由 **U15** 决定；必须标明是候选、未决策、不得写成冻结定义，并记录与 2.2.3 §3.3 及现有代码的差异 | §7.4、§7.5、§13.1-U15、§17-C4 | 候选 + 未决 + 差异三段 | **是**（与 2.2.3 §3.3 表述冲突，已登记为 C4） |
| **D2-C5** | 结束确认时间差改用**通式** `end_detection_confirmed_at − end_time = (confirm_k − last_good_k)·dT`；仅在连续窗口几何、无缺失窗口等**列出条件**成立时才可简化为 `end_confirm·dT`；不得无条件宣称恒等式 | §9.3、§13.1-U16-adjacent、§17-C5 | 通式为主，简化式为条件等价 | **是**（与 2.2.3 §3.4"保留"的无条件表述冲突，已登记为 C5） |
| **D2-C6** | 多段重叠处理保留 **截断后者 + warning**；必须明确起点如何截断、截断后如何复查最小段长、不满足时如何进 `rejected_segments`、warning 如何记录、禁止静默截断；旧文档未充分定义者列为**待确认子项**，不得编造 | §8.3、§13.2-U17 | 六项强制要求 + 5 项待确认子项 | **是**（v4 §10.3 曾把"截断后者"列为禁用表述，已按 D2-C6 改写，见 C6） |
| **D3** | MCP 架构决策为**新增第 7 个 Tool：`detect_steady_state`**；本轮只写接口规范，**不得实际新增 Tool 或修改 Server**；必须写明与现有 6 个工具的关系、输入数据来源、职责边界 | §3.2、§3.3、§3.4、§18.2 | 决策写明 + 实现授权分离 | **是**（v4 §19.3"不得新增正式 MCP Tool"与决策方向相反，已改写并登记为 C7） |
| **D4** | 保留旧 **U4 = 结束判据是否引入 ε 容差**；v4 中"最小段长浮点容差"问题**重新分配编号**为 **U18**；全文核对 U1–U18 编号唯一、语义稳定、引用一致 | §13.1 总表、§13.4 编号变更记录 | U4 复位 + 新增 U18 | 否（属编号修复） |
| **D5** | **U12 与 U14 分开**：U12 = 是否对外输出真实 `R`、`k_cand` 等起点检测内部诊断量；U14 = 是否对外输出 j/k 诊断索引映射；二者不得合并、不得互相引用为同一问题 | §13.1 明细、§10.2 诊断字段 | 两条独立定义 | 否（属登记修复） |
| **D6** | 冻结组织采用 **v5 + 2.2.3 联合依据**；但 v5 必须完整写明接口契约（签名、12 参数、内部参数与阈值、判据与结束模式、校验顺序、返回 schema、段/顶层字段、`rejected_segments`、`warnings`、`parameters` 回显、status 与异常、数据来源、Tool 关系、时间字段、测试验收、历史数值证据、代码事实引用、未决登记）；对 2.2.3 已有定义**原样继承**，只有用户明确裁定的条目才允许修订，且逐项写入修订记录 | §4–§16 全部、§1.4 | 全文自包含 | 否 |
| **D7** | 冻结前建立**只读基线快照**；本轮只在文档中**规定**基线要求，不实际创建快照、不修改其他文件 | §18.3 | 规定与执行分离 | 否 |

## 1.3 v4 → v5 逐项差异（补齐 v4 缺失的契约内容）

v4 实体（1,650 行）在算法争议上较细，但接口契约被大幅抽空。v5 修订分两类：**(A) 补齐**（v4 缺失、2.2.3 已有）、**(B) 改写**（D1–D7 裁定）。

| # | 项目 | v4 实体状态 | v5 处理 | 类型 | 依据 |
|---|---|---|---|---|---|
| 1 | 12 个用户参数表 | 5 行文字 + "应沿用已审核的参数冻结文档" | 完整表 + 逐参数说明 + 状态列 | A | D6、2.2.3 §5.1 |
| 2 | 内部参数与阈值 | 仅定性；`thr_*` 全文 0 次 | 完整表 + 状态标注 | A | D6、2.2.3 §5.3 |
| 3 | 函数签名与返回类型 | 全文无 `def detect_steady_state` | 完整签名 + 与 6 个工具对照 | A | D6、2.2.3 §9、2.2.1 §2.1 |
| 4 | 与现有 Tool 的关系/数据来源/职责边界 | 无 | 新增 §3.2–§3.4（含 D3） | A+B | D3 |
| 5 | 顶层字段表（12 必需） | 自然语言 10 项，字段名被改写 | 恢复精确字段名 + 类型 + 空值语义 | A | 2.2.3 §10.2 |
| 6 | 每段字段表 | 10 字段，缺 `segment_index`/`baseline_*` 类型/`window_indices` | 完整表 + 计算来源 + 代码对应 | A | 2.2.3 §10.1、v3 |
| 7 | `rejected_segments` | 降级为"可考虑增加"的扩展字段 | 恢复为**必需容器** + 结构定义 | A | 2.2.3 §10.1、§11-11 |
| 8 | `parameters` 回显 / `warnings` | 仅字段名 | 结构 + `frozen:false` + 必含条目 | A | 2.2.3 §10.2、§14-11 |
| 9 | 参数校验 16 条与顺序 | 只有 7 类异常，无顺序、无文本 | 恢复 16 条 + 顺序 + 文本示例 | A | 2.2.3 §7 |
| 10 | 周期→窗口索引换算与整除约束 | 只有 20 kHz 特例 | 恢复规则 1–6 + 默认映射表 | A | 2.2.3 §4 |
| 11 | 五种 `end_mode` 完整定义 | 只有 `deviation+pp` 一种 | 恢复 5 行模式表（严格 `>`、无 ε） | A | 2.2.3 §12.1、v3 L178–206 |
| 12 | 历史实验数值证据 | 全定性；`191/68/123`、`6.50` 均未出现 | 数值表 + 实验编号 + 证据等级 | A | 2.2.3 §6、1.6 报告、audit exp1–4 |
| 13 | 代码事实引用（文件:行 + 函数） | "第 N 行" 0 次 | 每条 `[CODE FACT]` 附 `文件:行` | A | v3/v4 实读 |
| 14 | 修订记录 / 追溯编号 | 无 | §1.3、§1.4、§13.4 | A | 本轮 |
| 15 | `segment_duration_s` 未确认结束口径 | `None`（写入 A 类强制检查） | `data_end − steady_start` | B | **D1** |
| 16 | 状态标记体系 | 定义 7 种但正文 0 处使用 | 全文实际使用 | A | §1.7 |
| 17 | 结束确认时间差 | 通式（正确）+ 未标注对 2.2.3 的修订 | 通式 + 适用条件 + 冲突登记 | B | **D2-C5** |
| 18 | 多段重叠 | "不得仅写截断后者" + U17 | "截断后者 + warning" 为已定策略，细节待确认 | B | **D2-C6** |
| 19 | 第 7 个 MCP Tool | §19.3"不得新增正式 MCP Tool" | 6→7 为已接受架构决策，实现仍需授权 | B | **D3** |
| 20 | `U4` 编号 | 指"最小段长 ε 取值" | 复位为"结束判据 ε"；最小段长 ε 新开 **U18** | B | **D4** |

## 1.4 与 2.2.3 原冻结定义的差异（仅 D1–D7 授权范围内）

**原则（D6）**：对 2.2.3 已有定义**原样继承**；只有用户明确裁定的条目才允许修订，并须在本表逐项登记。本表未列出的条目一律视为"原样继承 2.2.3"。

| # | 2.2.3 原定义（位置） | v5 定义（位置） | 是否修订 | 授权 |
|---|---|---|---|---|
| 1 | §3.4 无条件恒等式 `= end_confirm·dT`（2.2.1 §4.1 亦写"恒等于"） | 通式 `(confirm_k − last_good_k)·dT`；`end_confirm·dT` 降为条件等价式（§9.3） | **修订** | D2-C5 |
| 2 | §3.3 `last_good = max(A, first_bad − 1)`（定义表述） | 候选：`end_mode_compatible=True` 向前搜索（§7.4）；**U15 未决** | **修订（候选）** | D2-C4 |
| 3 | §4 规则 3：`trend` 比较 `k` 与 `k − N_trend`（k 空间） | 候选：j 空间 `windows[j − N_trend]`（§6.9）；**U13 未决** | **修订（候选）** | D2-C3 |
| 4 | §11-12：重叠"截断后者 + warnings" | 保留策略，补齐六项强制要求（§8.3） | **补充** | D2-C6 |
| 5 | §10.1 `segment_duration_s` 两分支 | 公式保留；`duration_to_data_end_s` 语义明确为"截至数据末端的观测长度"（§9.4） | **补充语义** | D1 |
| 6 | §10.1 每段 12 必备 + 4 诊断 | 13 必需 + 5 诊断（§10.2） | **补充** | D6 |
| 7 | §10.2 `status` 4 值 + §11 文本前缀 | §11 给出 status + message + 前缀的确定性映射 | **澄清** | D6 |
| 8 | §9.1 工具数 6→7「已接受」 | 保留并上升为 D3；明确"决策 ≠ 本轮实现授权" | **补充** | D3 |
| 9 | §13 U1–U9 | 语义保留；新增 U18；U4 复位 | **补充** | D4 |
| 10 | §7.1 校验 16 条 | 原样继承（逐字恢复） | 无 | D6 |
| 11 | §5.1 参数表 12 项 | 原样继承 + 增 bool 列与参数间约束列 | 补充列 | D6 |
| 12 | §12.1 五种 `end_mode` | 原样继承 + 补代码行号 | 无 | D6 |
| 13 | §6 A/B 阈值 | 原样继承（B 组不进入正式接口） | 无 | D6 |
| 14 | §8.1 ε = 1e−12 s（候选）、T1–T4 | 原样继承；未决编号 U4 → **U18** | 编号修订 | D4 |

## 1.5 尚未解决的冲突（不在本轮自行裁定）

| 冲突号 | 内容摘要 | 涉及方 | 处理 |
|---|---|---|---|
| C1 | `segment_duration_s` 未确认结束口径 | 2.2.2 §9-10（未决）↔ 2.2.3 §10.1/§12 ↔ v3 代码（到 `data_end`）↔ v4（`None`） | **D1 裁定为到 `data_end`**；v4 的 `None` 路线作废（§17-C1） |
| C2 | `status` 4 值与文本前缀并存 | v4 §13.2（4 值 + 未定义 message）↔ 2.2.3 §11（前缀） | §11 给出映射；**承载文本的字段名仍未定义**，登记 U19 |
| C3 | 趋势回看空间 | 2.2.3 §4 规则 3（k）↔ 代码（j）↔ D2-C3（j 候选） | 三层并列 + U13（§6.9） |
| C4 | `last_good` 定义 | 2.2.3 §3.3 ↔ 代码（`max(A, first_bad−1)`，无兼容检查）↔ 候选（向前搜索） | 候选 + U15（§7.4/§7.5） |
| C5 | 结束确认时间差 | 2.2.3 §3.4（无条件 `end_confirm·dT`）↔ 通式 | 通式 + 4 条件（§9.3） |
| C6 | 多段重叠 | 2.2.3 §11-12（截断后者）↔ v4 §10.3（禁止该表述）↔ D2-C6 | 保留策略 + 待确认子项（§8.3） |
| C7 | MCP 工具数 | 2.2.3 §9.1/§12（6→7 已决策）↔ v4 §19.3（不得新增）↔ D3 | 架构决策成立，实现另需授权（§3.2） |
| C8 | U4 编号语义 | 2.2.3 §13（结束判据 ε）↔ v4 §15.2/§11.1（最小段长 ε） | D4 复位 + U18（§13.4） |
| C9 | 窗口网格生成方式 | 代码用累加 `start += stride`（v3 L90/L102）↔ 2.2.3 D1 冻结乘法 `t0 = data_start + k·dT` | 乘法形式为准（§2.3）；代码差异已登记 |
| C10 | `end_confirm` 默认值 | 代码 5（v3 L51）↔ 冻结 20（2.2.3 D2） | 冻结 20；代码现值属实验值（§4.1） |
| C11 | `min_segment_s` vs `min_segment_cycles` | 代码绝对时间 0.0005 s（v3 L53）、无容差比较（L327）↔ 接口周期单位 + ε | 周期单位 + ε（§8.2）；差异已登记 |
| C12 | 长趋势阈值 | 代码与短趋势**共用**一组（`triple(index, long_lookback)` 复用 `passed()`，v3 L158–169）↔ 2.2.3 §6.4 要求结构分离、数值待定 | 结构分离为 `[APPROVED]`，数值 `[UNRESOLVED]`（§5.3、U1） |

完整登记表见 **§17**。

## 1.6 文档状态声明

当前可以宣称：

1. 接口契约（签名、参数、校验、schema、status、时间字段）**已在本文件内完整写出**，可独立阅读实现。
2. 代码事实、用户决策、候选方案、未决事项**已分级标注**（§1.7）。
3. 与 2.2.3 的全部差异**已逐项登记**（§1.4、§17）。

当前**不能**宣称：

- 接口已冻结；算法已冻结；算法已验证。
- 缺失窗口语义（U13）、`last_good`（U15）、多段冲突细节（U17）、长趋势阈值（U1）、`min_segment_cycles` 最终值（U8/U18）已确定。
- 已授权实现代码、已授权新增第 7 个 Tool。

## 1.7 规范状态标记体系（全文实际使用）

| 标记 | 含义 | 可被实现直接采用？ |
|---|---|---|
| `[CODE FACT]` | 代码实读确认的历史行为（附 `文件:行`） | 否（仅追溯，可能有缺陷） |
| `[APPROVED]` | 已由人工决策或已审核文档明确批准 | 是 |
| `[USER DECISION]` | 本轮用户决策（D1–D7）落地项 | 是 |
| `[CANDIDATE]` | 候选方案，待人工批准 | 否 |
| `[UNRESOLVED]` | 未决，不得作为实现依据 | 否 |
| `[IMPLEMENTATION BLOCKED]` | 缺决策/验证，当前不能实现 | 否 |
| `[EXPERIMENTAL]` | 有实验观察，不可外推 | 否（不得写入默认值） |

强制规则：

1. **不得把 `[CODE FACT]` 自动解释为 `[APPROVED]`。**
2. **不得把 `[CANDIDATE]` 写成实现要求。**
3. 同一段落同时含事实与候选时，必须分行标注。

## 1.8 本轮操作边界

允许：阅读代码与文档；修改本文件；静态数学推导；设计测试用例。

禁止（本轮已全部遵守，核验见 §19）：修改 `server\mcp_server.py` 或任何 MCP Tool；修改 v1–v5 实验脚本、`latest_simulation.json`、`results\runs`、`results\waveforms`；运行 PLECS 仿真或调用 `plecs.set/save/load/simulate`；重启 MCP Server；新增/删除/移动/重命名文件；自行裁定未决项。

# 2. 术语、符号与时间模型

## 2.1 原始采样与输入数据

原始波形由采样点序列组成：

\[
(t_i,\ x_i),\quad i=0,1,\ldots,N-1
\]

- \(t_i\)：原始采样时间（s），**不要求均匀**；
- \(x_i\)：通道采样值（单位随通道）；
- \(N\)：采样点数。

`[CODE FACT]` 输入合法性由 `validate_series()`（`m15_2_2_1_2_steady_v2.py:67–82`）保证：

| 检查 | 规则 | 违反时 |
|---|---|---|
| 长度一致 | `len(t) == len(v)` | 抛 `ValueError` |
| 点数 | `len(t) >= 2` | 抛 `ValueError` |
| 时间有限 | 全部 `math.isfinite` | 抛 `ValueError` |
| 时间严格递增 | `t[i] > t[i-1]` | 抛 `ValueError("时间点重复或倒序：… -> …")` |
| 值有限 | 全部 `math.isfinite` | 抛 `ValueError` |

`[APPROVED]` 数据来源固定为 **`latest_simulation`（MCP Server 内存全局）**，不接受用户上传 Time/Values（2.2.3 §9.2、2.2.1 §2.1）。该字典的关键键：

| 键 | 类型 | 来源（`server\mcp_server.py`） |
|---|---|---|
| `time` | list[float] | `analyze_waveform` 同源（L777） |
| `values` | list[list[float]] | 通道二维列表（L778） |
| `model_name` | str | 仿真/加载时写入 |
| `source_kind` | str | `"simulate"`（L699）/ `"restore"`（L316）/ `"load"`（L1071） |
| `source_run_id` | str | `persist_result["run_id"]`（L698）/ `run_id`（L1070） |

## 2.2 符号表

| 符号 | 含义 | 单位 | 定义 |
|---|---|---|---|
| \(f_{sw}\) | 开关频率 | Hz | 用户参数 `switching_frequency_hz` |
| \(T_s\) | 开关周期 | s | \(T_s = 1/f_{sw}\) |
| \(C_w\) | 窗口长度（周期数） | 开关周期 | `window_cycles`，默认 10 |
| \(S_c\) | 滑动步长（周期数） | 开关周期 | `step_cycles`，默认 1 |
| \(W\) | 窗口长度 | s | \(W = C_w/f_{sw}\) = \(C_w\cdot T_s\) |
| \(dT\) | 滑动步长 | s | \(dT = S_c/f_{sw}\) = \(S_c\cdot T_s\) |
| \(C\) | 起始确认窗口数 | 窗口数 | `start_confirm`，默认 5 |
| \(E_c\) | 结束确认窗口数 | 窗口数 | `end_confirm`，默认 20 |
| \(N_{trend}\) | 短趋势回看步数 | 窗口数 | \(N_{trend} = \text{trend\_lookback\_cycles}/S_c\) |
| \(N_{long}\) | 长趋势回看步数 | 窗口数 | \(N_{long} = \text{long\_lookback\_cycles}/S_c\) |
| \(N_{sub}\) | 子窗口数 | — | `subwindow_count = 5`（内部常量） |
| \(C_{sub}\) | 每个子窗口的周期数 | 开关周期 | \(C_{sub} = C_w/N_{sub}\)，默认 2 |
| \(L_{min}\) | 最小有效段长 | s | \(L_{min} = \text{min\_segment\_cycles}/f_{sw}\) |
| \(\varepsilon\) | 浮点容差 | s | 候选 \(10^{-12}\)（U18） |
| \(k\) | **几何窗口索引** | — | \(k = 0,1,2,\ldots\)，按名义网格递增 |
| \(j\) | **有效窗口序列索引** | — | 成功生成窗口在 `windows` 列表中的下标 |
| \(k0\) | 当前连续序列起点（`ok_run_start`） | 几何 \(k\) | 见 §6.5 |
| \(R\) | 状态机计数 `run` | — | 连续满足起始相邻判据的计数，**不是索引差** |
| \(A\) | 接受窗口索引 | 几何 \(k\) | 首个同时满足 \(R \ge C\) 且 `complete_ok is True` 的窗口 |
| \(k_{cand}\) | 候选窗口索引 | 几何 \(k\) | 本段内首个 `complete_ok is True` 的窗口 |
| \(first\) | 段起点回溯窗口索引 | 几何 \(k\) | \(\max(k0,\ A - C)\) |
| \(first\_bad\) | 第一个**生效**不兼容窗口索引 | 几何 \(k\) | 最终确认的那段连续不兼容序列的首窗 |
| \(confirm_k\) | 结束确认窗口索引 | 几何 \(k\) | 达到 \(E_c\) 的最后一个不兼容窗口 |
| \(last\_good\) | 结束边界前最后一个兼容窗口索引 | 几何 \(k\) | 定义见 §7.4（U15 未决） |
| \(data\_start\) / \(data\_end\) | 数据起止时刻 | s | `time[0]` / `time[-1]` |

`[APPROVED]` 时间差换算：\(t_0(k) = data\_start + k\cdot dT\)，\(t_1(k) = t_0(k) + W\)，故

\[
t_1(k_2) - t_0(k) = (k_2 - k)\cdot dT + W
\]

**该式中 \(W\) 不可省略**；任何"索引差 × dT 即时间差"的说法只在两端同类（都用 \(t_0\) 或都用 \(t_1\)）时成立（见 §9.3）。

## 2.3 名义窗口网格（非采样点时刻）

```
dT   = step_cycles / f_sw
W    = window_cycles / f_sw
t0(k) = data_start + k * dT
t1(k) = t0(k) + W
窗口 k 的样本集合 = { i | t0(k) <= time[i] <= t1(k) }      # 双闭区间
```

`[CODE FACT]` 代码等价行为：`build_windows()`（`m15_2_2_1_3_steady_v3.py:82–104`）以 `start = t[0]`（L90）为起点、循环内 `start += stride`（L102）做**浮点累加**，循环条件 `start + width <= t[-1] + 1e-15`（L92），窗口指标为 `None`（不足 2 点）时该窗口**不进入** `windows` 列表（L96–100）。

`[APPROVED]` 冻结采用**乘法形式** \(t_0(k) = data\_start + k\cdot dT\)（2.2.2 D1 / 2.2.3 D1），理由：累加误差量级 ≤ \(10^{-17}\) s（相对 \(dT\) 约 \(2\times10^{-13}\)），不影响历史结论，但正式实现必须改用乘法。

`[APPROVED]` 必须声明：\(t_0/t_1\) 是**名义网格时刻**，不是原始采样点时刻；实际样本来自**非均匀** `Time` 数组，指标按真实时间梯形积分、以**实际覆盖跨度** `time[hi] - time[lo]` 归一化（该跨度一般 ≠ \(W\)，见 §2.4）。

## 2.4 窗口指标与子窗口指标

`[CODE FACT]` 外层指标由 `window_metrics()` 计算（`m15_2_2_1_2_steady_v2.py:90–110`）：

| 量 | 定义（代码） | 行号 |
|---|---|---|
| 样本集合 | `t0 <= point <= t1`（**双闭区间**） | L93 |
| 最少样本 | `< 2` ⇒ 返回 `None`（窗口不计入列表） | L96–97 |
| 归一化跨度 | `span = seg_t[-1] - seg_t[0]`（**实际覆盖跨度**，非 \(W\)） | L98 |
| 时间加权均值 | `mean = Σ[(x_i+x_{i+1})/2·Δt_i] / span`（梯形） | L101–108 |
| 时间加权 RMS | `rms = sqrt(max(Σ[(x_i²+x_{i+1}²)/2·Δt_i] / span, 0))` | L105/108 |
| 峰峰值 | `pp = max(x) - min(x)`（**非**时间加权） | L109 |

数学形式（`[APPROVED]`，2.2.1 §3.1）：

\[
\overline{x}=\frac{1}{t_{hi}-t_{lo}}\int_{t_{lo}}^{t_{hi}}x(t)\,dt,\qquad
x_{rms}=\sqrt{\frac{1}{t_{hi}-t_{lo}}\int_{t_{lo}}^{t_{hi}}x^2(t)\,dt},\qquad
pp = x_{max}-x_{min}
\]

其中 \(t_{lo}=time[lo]\)、\(t_{hi}=time[hi]\) 为**实际**覆盖端点（故分母 ≠ \(W\)）。

`[CODE FACT]` 子窗口指标由 `sub_metrics()` 计算（`m15_2_2_1_3_steady_v3.py:57–79`）：

```python
width = (t1 - t0) / sub_count                     # L60
scale = max(outer["pp"], abs(outer["mean"]), 1e-12)   # L73
S_mean = (max(means) - min(means)) / scale        # L76
S_rms  = (max(rmss)  - min(rmss))  / scale        # L77
S_pp   = (max(pps)   - min(pps))   / scale        # L78
if len(means) < 2:  S_* = None                    # L70–71
```

`[APPROVED]` 定义要点（2.2.3 D8 + R3）：

1. 子窗口**周期数** \(C_{sub} = C_w / N_{sub}\)，默认 \(10/5 = 2\) 周期（100 µs @20 kHz）；"每子窗 2 周期"只是默认值下的数值，不是定义。
2. 必须强制 \(C_w \bmod N_{sub} == 0\)，否则 **参数错误**（禁止浮点子窗口周期、禁止静默取整）。
3. 三个离散度量的分母 **`scale` 三者共用**：`max(outer.pp, |outer.mean|, 1e-12)`——分别用各自的 `pp`/`mean` 会导致三指标不可比。
4. 子窗口数 < 2 ⇒ `S_* = None`（该窗口 `sub_ok_*` 为 `False`，因 `None <= thr` 为假）。

## 2.5 单位与量纲一致性

| 类别 | 单位 | 说明 |
|---|---|---|
| 时间量（`t0/t1/steady_start/end_time/…`） | s | 全部由窗口端点或 `time[]` 生成 |
| 计数/索引（`*_cycles`, `*_confirm`, `k`, `j`） | 开关周期 或 窗口数 | **不得直接当时间用** |
| 相对量（`S_*`, `step d_*`, `trend`, `long`） | 无量纲（比值） | 分母见 §2.4 |
| 阈值（`thr_*`） | 无量纲 | 与基线 `pp`/`mean`/`rms` 成比例 |
| 通道值（`baseline_mean/rms/pp`） | 与通道同单位 | 不参与阈值比较的量纲换算 |

**强制**：所有公式若混合时间量与索引量，必须显式写出换算（\(\times dT\) 或 \(/f_{sw}\)），不得隐式转换。

## 2.6 双索引体系与命名约定

稳态检测必须同时维护两种索引，**禁止混用**。

| 索引 | 含义 | 是否连续 | 用途 |
|---|---|---|---|
| \(k\)（几何） | 名义网格上的窗口位置；即使窗口无法计算，其几何位置仍存在 | 连续 | 时间定位、跨度计算、索引差×\(dT\) |
| \(j\)（有效序列） | 实际成功生成窗口在 `windows` 列表中的下标 | 连续，但**与 \(k\) 不同步** | 列表访问、回看（`windows[j-N]`） |

示例（缺失窗口：

| 几何 \(k\) | 有效 \(j\) |
|---:|---:|
| 100 | 0 |
| 101 | 1 |
| 102 | 2 |
| 103 | 缺失 |
| 104 | 3 |
| 105 | 4 |

**命名约定（全文强制）**：

1. 后缀 `_j` 表示该量处于**有效序列空间**（例：`A_j`、`first_j`、`first_bad_j`、`confirm_j`、`last_good_j`）；
2. 后缀 `_k` 表示该量处于**几何窗口空间**（例：`A_k`、`k0_k`、`first_k`、`first_bad_k`、`confirm_k`、`last_good_k`、`k_cand_k`）；
3. 带换算的写法必须显式：\(k = k(j)\)（由 `windows[j]["k"]` 取值）、\(j = j(k)\)（构造 `k → j` 字典）；
4. **同一公式内不得混用 `_j` 与 `_k`**；若必须换算，须单独一行写出换算，再代入；
5. 时间字段一律由窗口时间戳生成（`windows[j]["t0"]`/`["t1"]`），**不得**用列表位置直接换算时间；
6. 输出中的 `window_indices` 必须**显式标注空间**（§10.2 给出 `*_j` / `*_k` 双记录）。

`[CODE FACT]` 现有实验脚本**只保存 `j`**：`windows` 列表元素无 `k` 字段（`build_windows()` L94–100 生成），遍历变量 `index` 即 \(j\)；`detect()` 中 `first = max(ok_start or 0, accept - confirm)`（L246–247）与 `last_good = max(cur["accept_idx"], first_bad - 1)`（L304）均为 **\(j\) 空间**运算。`[UNRESOLVED]` 缺失窗口存在时，`j` 空间差值与几何差值的偏离量取决于 U13（§6.9）。

# 3. 完整接口定义

## 3.1 工具签名（`detect_steady_state`，第 7 个 MCP Tool）

`[APPROVED]` 完整签名（逐字来自 2.2.3 §9，含 1 个待冻结参数；`[USER DECISION]` D3 确认其为第 7 个 Tool）：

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
    min_segment_cycles: int = 10,        # ⏳ 暂定默认值，尚未正式冻结（见 §8.2 / U8 / U18）
    end_mode: str = "deviation+pp",
    end_confirm: int = 20,
    threshold_profile: str = "default",  # 仅接受 "default"
    verbose: bool = False,
) -> str
```

| 签名要素 | 约定 | 状态 |
|---|---|---|
| 参数个数 | **12**（顺序如上，实现必须保持一致，便于按位置调用） | `[APPROVED]` |
| 返回类型 | **`str`**（纯文本报告），与 `get_component` / `analyze_waveform` / `list_simulation_runs` / `load_simulation_run` 一致 | `[APPROVED]` |
| 内部实现 | 算法层返回 `dict`（§10 schema），包装层渲染为 `str`；**不得**向客户端返回 JSON 或抛栈 | `[APPROVED]` |
| `structured_output` | 不使用（`plot_waveform` 才需要 `structured_output=False`） | `[APPROVED]` |
| `strict_start` | **不存在**（子窗口判据固定内部常量 `all3`） | `[APPROVED]` |
| `threshold_profile` | 只接受 `default` | `[APPROVED]` |
| `min_segment_cycles` | **待冻结参数**（暂定 10） | `[APPROVED]`（该状态本身）+ `[UNRESOLVED]`（取值） |
| 签名整体 | "草案，含 1 个待冻结参数"，**不宣称已完全冻结** | `[APPROVED]` |

**与设计稿（2.2.1 §2.1）的差异**（记录以追溯）：

1. **删除 `strict_start: bool`**，子窗口判据固化为内部 `all3`；
2. 新增显式 `trend_lookback_cycles`（原写作"= `start_confirm`"），默认 5；
3. `end_confirm` 默认由代码现值 5 改为 **20**（2.2.3 D2）；
4. `min_segment_cycles` 取代 `min_segment_s`（2.2.3 D3）；
5. 参数顺序按 2.2.3 §9 排列（与 2.2.1 的排列顺序不同，但集合等价）。

## 3.2 与现有 6 个 MCP Tool 的关系（D3）

`[CODE FACT]` 现有工具（`server\mcp_server.py`，`@mcp.tool()` 共 6 处）：

| # | 工具 | 定义行 | 返回 | 与本工具的关系 |
|---|---|---|---|---|
| 1 | `get_component` | L597 | `str` | 无关（模型参数读取） |
| 2 | `simulate_model` | L615 | `str` | **禁止相互调用**：本工具**不**运行仿真；仿真结果由用户先调用它产生 |
| 3 | `analyze_waveform` | L752 | `str` | **并列关系**：同为"读 `latest_simulation` 做波形分析"。`analyze_waveform` 只给统计量，**不做稳态检测**；本工具不做统计报告 |
| 4 | `list_simulation_runs` | L988 | `str` | 无关（历史归档列举） |
| 5 | `load_simulation_run` | L1049 | `str` | **上游**：它把历史记录装入 `latest_simulation` 并置 `source_kind="load"`（L1070–1071），本工具随后可分析 |
| 6 | `plot_waveform` | L1241（`structured_output=False`） | `str` + 图片 | 并列；本工具不画图、不写 PNG |

`[USER DECISION]` **D3 架构决策**：新增第 7 个 Tool `detect_steady_state`，**总数为 7**。

- 该决策**只确定架构位置**，不改变现有 6 个工具的名称、参数、返回格式与行为；
- 实现时**不得**通过扩展 `analyze_waveform` 的入参或返回来替代新工具（会破坏其现有返回格式，2.2.2 §9-8 已排除）；
- 本轮**未新增任何 Tool**，`@mcp.tool()` 计数仍为 6（核验见 §19）。

`[APPROVED]` 一致性约定（2.2.1 §2.2，逐项对齐）：

| 约定 | 现有工具 | 本工具 |
|---|---|---|
| 数据来源 | `latest_simulation`（`source_kind` / `source_run_id` 可追溯） | 同 |
| 通道索引基数 | 0 基（`analyze_waveform` / `plot_waveform`） | 0 基 |
| 开关频率默认 | `analyze_waveform`：20000.0（L756） | 20000.0 |
| 无数据时 | 返回文本提示，不抛异常（L774–775） | 同 |
| 异常时 | `分析失败：<type>: <msg>` 文本 | `检测失败：<type>: <msg>` |
| 是否写文件 | 否 | **否**（不写 JSON、不写 PNG） |

## 3.3 数据来源与输入边界

`[APPROVED]`（2.2.3 §9.2、2.2.2 §6.2）：

| 约束 | 内容 |
|---|---|
| 数据来源 | **仅** `latest_simulation`（内存）；**不接受**用户上传 `Time`/`Values` |
| 通道取值 | `latest_simulation["values"][channel_index]`；越界 ⇒ §11 第 2 行 |
| 不仿真 | 不调用 `simulate_model`、不发起任何 PLECS RPC |
| 不改模型/数据 | 不调用 `plecs.set`；**不修改** `latest_simulation`（只读）；不写任何文件 |
| 不联网 | 不下载、不上传 |
| 只读纪律 | 算法全程对输入 `time` / `values` 只读；不排序、不去重、不重采样 |

**必须回显来源**（便于追溯分析对象）：`model_name`、`source_kind`、`source_run_id`、`data_point_count`（§10.1）。`source_kind` 的写入点见 `[CODE FACT]` §2.1。

`[UNRESOLVED]` `source_kind` 的合法值集合在服务端未集中定义（分别硬编码 `"restore"` L316、`"simulate"` L699、`"load"` L1071），本工具**透传**，不做校验或枚举约束。

## 3.4 职责边界：做什么 / 不做什么

`[APPROVED]` 本工具**只做**一件事：

> 在 `latest_simulation` 的指定通道上，按名义窗口网格计算指标与判据，识别稳态区间（起点、终点估计、结束确认状态），并以文本报告 + 内部 dict 返回。

明确**不做**（D 类 7 项，2.2.3 §5.5）：

| # | 不做的事 | 原因 |
|---|---|---|
| 1 | 多通道联合检测 | 当前逐通道；无联合判据实验 |
| 2 | 自动识别开关频率 | `f_sw` 必须用户给定 |
| 3 | 频谱 / 窄带能量检测 | 10 kHz 与 \(C_{sub}\) 同周期的结构性盲区无法覆盖（§14） |
| 4 | 自动合并相邻稳态段 | 慢漂移拆出的多段保持分离 |
| 5 | 非整周期窗口 | `window_cycles` 必须整数周期；子窗亦须整数周期 |
| 6 | 修改仿真参数 | 不触碰 `MaxStep` / `TimeSpan` |
| 7 | 重新运行仿真 | 不调用 `simulate_model` |

补充禁止：不裁剪/重采样/插值数据；不把缺失窗口当兼容或不兼容（U13）；不输出未经批准的诊断量（U12/U14）。

## 3.5 内部函数分层（实现建议，不照搬实验脚本）

`[CANDIDATE]` 分层来自 2.2.1 §6，**不改变数学定义**，仅约束实现结构：

| 层 | 函数（建议名） | 输入 | 输出 | 职责 |
|---|---|---|---|---|
| 1 | `_validate_input(sim, channel_index, cfg)` | `latest_simulation`、通道号、参数 | `(time, values)`、`window_spec` | 判空、越界、长度、严格递增、有限性、参数合法性（§12）；非法抛 `ValueError` |
| 2 | `_build_windows(time, spec)` | `time`、\((W, dT)\) | `list[Window]`（`k`、`t0/t1`、`lo/hi`） | 网格与 `bisect` 定位；\(t_0 = data\_start + k\cdot dT\) |
| 3 | `_metrics(time, values, lo, hi)` | 样本索引区间 | `mean/rms/pp/n/cover0/cover1` | 梯形积分 + 实际跨度为分母；**双闭区间** |
| 4 | `_sub_metrics(time, values, window, spec)` | 窗口对象 | `S_mean/S_rms/S_pp` | 等分 \(N_{sub}\) 份，复用第 3 层；`scale` 按 §2.4 |
| 5 | `_evaluate(windows, cfg)` | 已含指标的窗口列表 | 就地补充 `d/step_ok/trend/trend_ok/long/long_ok/sub_ok_*/sub_ok/complete_ok` | 纯计算；`None` = 不可判定，**不得当 True** |
| 6a | `_find_starts(windows, cfg)` | 已评估窗口 | `list[raw_segment]` | 维护 `run`/`k0`/`k_cand`；边界钳制；段结束后继续搜索 |
| 6b | `_is_incompatible(window, baseline, cfg)` | 单窗口 + 基线 | `bool` | 五种 `end_mode` 分支；`end_run ≥ end_confirm` 触发 |
| 7 | `_finalize_segments(raw, data_end, cfg)` | 原始段 | 段列表 + `rejected` | 边界钳制、最小段长（含 ε）、重叠自检（§8） |
| 8 | `_summarize(segments, meta, cfg)` | 段 + 元数据 | 完整 dict（§10） | 派生字段、`warnings`、`status` |
| 9 | `detect_steady_state(...) -> str` + `_format_report(dict) -> str` | 工具参数 | 文本报告 | 读 `latest_simulation`、调 1→8、异常转文本；**唯一**接触 MCP/全局的层 |

`[APPROVED]` 分层纪律：第 1–8 层为**纯函数**（不读全局、不写文件、不打印），第 9 层负责 I/O 与异常转换（2.2.1 §6 原则）。`[CANDIDATE]` 用 `SteadyConfig` dataclass 合并参数，避免 20 余个位置参数在层间传递出错。

性能与数据量（`[APPROVED]` 设计目标，非验收指标）：

| 项 | 当前真实数据 | 说明 |
|---|---|---|
| 采样点 | 5,587（非均匀，1.08e−19 ~ 2.0e−6 s，均值 1.79e−6 s） | 2.2.1 §7.1 |
| 时间跨度 | 0.01 s | — |
| \(W\) / \(dT\) | 500 µs / 50 µs | 20 kHz |
| 窗口数 | \(\lfloor (T-W)/dT \rfloor + 1 = 191\) | 与实验一致 |
| 每窗口样本 | 267–281 | 远少于名义 \(W/dT\) |
| 复杂度 | 线性扫描 `O(N)`/窗口；`bisect` 后 `O(log N + n_w)` | 优化只改工程实现，不改数学定义 |

**禁止的"优化"**（会改变数学定义）：合并相邻窗口、抽样跳窗、用 FFT 近似 `pp`、把非均匀采样重采样为均匀网格。

# 4. 用户参数规范（12 项）

## 4.1 参数总表

`[APPROVED]` 除 `min_segment_cycles` 的**取值**外，本表逐项来自 2.2.3 §5.1（`[APPROVED]`）；"实验依据"列给出该默认值的来源，不得据此外推。

| # | 参数 | 类型 | 单位 | 默认值 | 取值范围 | 可空 | bool 处理 | 参数间约束 | 非法时行为 | 状态 |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | `channel_index` | int | — | **0** | `0 ≤ x < 通道数` | 否 | **拒绝 bool** | 无 | 文本「通道索引无效。当前共有 N 个输出通道，有效索引为 0～N−1。」 | `[APPROVED]` |
| 2 | `switching_frequency_hz` | float | Hz | **20000.0** | `> 0` 且有限（非 NaN/∞） | 否 | **拒绝 bool** | 决定 \(T_s, W, dT, L_{min}\) | 「switching_frequency_hz 必须为大于 0 的有限数值。」 | `[APPROVED]` |
| 3 | `window_cycles` | int | 开关周期 | **10** | `≥ 2`，且 `% subwindow_count == 0` | 否 | **拒绝 bool** | 被 `N_sub` 整除；`step_cycles ≤ window_cycles` | 「window_cycles 必须为 ≥ 2 的正整数。」/「必须能被 subwindow_count 整除…」 | `[APPROVED]` |
| 4 | `step_cycles` | int | 开关周期 | **1** | `1 ≤ x ≤ window_cycles` | 否 | **拒绝 bool** | 整除 `trend_lookback_cycles`/`long_lookback_cycles`/`min_segment_cycles` | 「step_cycles 必须为 1～window_cycles 的正整数。」 | `[APPROVED]` |
| 5 | `start_confirm` | int | 窗口数 | **5** | `≥ 1` | 否 | **拒绝 bool** | 决定 \(R \ge C\) 接受条件与 `first` 回溯深度 | 「start_confirm 必须为 ≥ 1 的正整数。」 | `[APPROVED]` |
| 6 | `trend_lookback_cycles` | int | 开关周期 | **5** | 正整数，`% step_cycles == 0` | 否 | **拒绝 bool** | \(N_{trend} = x/S_c\) 必须是正整数 | 「trend_lookback_cycles 必须为能被 step_cycles 整除的正整数。」 | `[APPROVED]` |
| 7 | `long_lookback_cycles` | int | 开关周期 | **20** | 正整数，`% step_cycles == 0` | 否 | **拒绝 bool** | \(N_{long} = x/S_c\) 正整数；要求总窗口数 `> N_long` | 「long_lookback_cycles 必须为能被 step_cycles 整除的正整数。」 | `[APPROVED]` |
| 8 | `end_mode` | str | — | **`"deviation+pp"`** | 5 个枚举值之一 | 否 | 非 bool 类型 | 决定 `incompatible()` 分支 | 「end_mode 非法：'xxx'。合法值为：deviation / step / step+sub / deviation+pp / deviation+rms+pp。」 | `[APPROVED]` |
| 9 | `end_confirm` | int | 窗口数 | **20**（代码现值 5，D2） | `≥ 1` | 否 | **拒绝 bool** | 影响结束延迟与位置敏感性（§13.4） | 「end_confirm 必须为 ≥ 1 的正整数。」 | `[APPROVED]` |
| 10 | `threshold_profile` | str | — | **`"default"`** | **仅** `{"default"}` | 否 | 非 bool 类型 | 无（B 组 `experimental_B` 不开放） | 「threshold_profile 当前仅支持 default（B 组 'experimental_B' 不开放）。」 | `[APPROVED]` |
| 11 | `min_segment_cycles` | int | 开关周期 | **10（暂定）** | 正整数 `≥ 1`（是否强制 `≥ window_cycles` 待决） | 否 | **拒绝 bool** | 与 `step_cycles` 整除关系；\(L_{min} = x/f_{sw}\) | 「min_segment_cycles 必须为 ≥ 1 的正整数。」 | **取值 `[UNRESOLVED]`（U8）/ 状态 `[APPROVED]`** |
| 12 | `verbose` | bool | — | **False** | `{True, False}` | 否 | **严格 bool**（int 0/1 也拒绝） | 不改变检测结果，只影响诊断输出 | 「verbose 必须为布尔值。」 | `[APPROVED]`（输出粒度 U6） |

要点（逐条强制）：

1. **本表是最终参数集合**：12 项，不多不少。`subwindow_count`、`start_sub_mode`、全部 `thr_*` **不是**用户参数（§5）。
2. **`min_segment_cycles` 的默认值 10 未被冻结**：任何文档、docstring、返回回显中都不得表述为"已批准默认值"；必须写"暂定/未冻结"（2.2.3 R2、§8.3；本文件 U8/U18）。
3. **`bool` 不得冒充整数**：Python 中 `isinstance(True, int) is True`，故第 1/3/4/5/6/7/9/11 项必须显式 `isinstance(x, bool)` 拒绝（§12.3）。
4. **不可空**：任何参数为 `None` ⇒ 类型错误（不得用 `None` 表示"用默认值"）。
5. **默认值不可外推**：全部实验基于 −3 A、`pp≈3.1 A`、20 kHz、10 ms 单一模型（§13.5）。

## 4.2 参数间数学约束（硬约束，违反即参数错误）

| # | 约束 | 说明 / 不满足时的后果 |
|---|---|---|
| 1 | `window_cycles % subwindow_count == 0` | \(C_{sub}\) 必须是整数周期；**禁止**浮点子窗口周期、禁止静默取整（2.2.3 R3） |
| 2 | `step_cycles ≤ window_cycles` | 步长大于窗口会产生非重叠窗口，指标不可比 |
| 3 | `trend_lookback_cycles % step_cycles == 0` | \(N_{trend}\) 必须是正整数 |
| 4 | `long_lookback_cycles % step_cycles == 0` | \(N_{long}\) 必须是正整数 |
| 5 | `min_segment_cycles % step_cycles == 0` | 整除性要求（2.2.3 §4 规则 2） |
| 6 | 总窗口数 `> N_long` | 否则 `long_ok` 永为 `None` ⇒ `status=no_segment`（数据不足，**不是**"无稳态"） |
| 7 | `ε ≤ min(dT, L_min) × 1e−6` | 内部自检；默认参数下上界 \(5\times10^{-11}\) s > \(10^{-12}\) ✅ |
| 8 | `threshold_profile == "default"` | 其它值一律参数错误（B 组不开放） |

**禁止的"宽容处理"**：不得把非法参数夹到合法范围（clamp）、不得对不可整除取整、不得把非法 `end_mode` 回退为默认模式——**必须报错**（§12.2）。

## 4.3 逐参数依据（数值来源可追溯）

| 参数 | 默认值的实验依据 | 证据等级 |
|---|---|---|
| `channel_index = 0` | 与 `analyze_waveform`/`plot_waveform` 的 0 基一致 | `[APPROVED]` |
| `switching_frequency_hz = 20000.0` | 与 `analyze_waveform` 默认一致（L756）；全部实验为该值 | `[APPROVED]` |
| `window_cycles = 10` | v1–v5 全部实验均用 10（500 µs @20 kHz）；真实数据 `S_pp` 分离度 214×（稳态 vs 过渡） | `[APPROVED]`（可覆盖） |
| `step_cycles = 1` | 全部实验；步长=1 时结束确认延迟最细 | `[APPROVED]`（可覆盖） |
| `start_confirm = 5` | v1–v4 全部算例（A–T、M–T）均用 5 | `[APPROVED]` |
| `trend_lookback_cycles = 5` | 代码 `span = params["confirm"]`（v3 L166）⇒ 与 `start_confirm` 同长；参数化后默认取同值 | `[APPROVED]` |
| `long_lookback_cycles = 20` | v4 O 算例 20/40/80；真实数据 20 → 起点 6.15 ms、40 → 7.15 ms、80 → 8.75 ms | `[APPROVED]`（可覆盖） |
| `end_mode = "deviation+pp"` | v4 U/V/W 五模式对比：`deviation` 漏检纹波阶跃；`step`/`step+sub` 对短扰动敏感；`deviation+rms+pp` 在本组用例与 `deviation+pp` 等价 | `[APPROVED]` |
| `end_confirm = 20` | v4 exp2：ec=5/10 对 5–500 µs 扰动 **20/20 误结束**；ec=20 仅 **1/20** | `[APPROVED]`（含位置敏感性，§13.4） |
| `threshold_profile = "default"` | v4 exp4：A 组稳态误拒 0/68、过渡误接受 6.50%（8/123） | `[APPROVED]` |
| `min_segment_cycles = 10` | 代码等价 0.5 ms（v3 L53）；v5 E3 五例单元测试（含边界） | **`[UNRESOLVED]`（U8）** |
| `verbose = False` | 逐窗口表 191 行起，默认不输出 | `[APPROVED]`（粒度 U6） |

## 4.4 参数状态汇总

| 状态 | 参数 | 数量 |
|---|---|---|
| `[APPROVED]` 且取值已冻结 | `channel_index`、`switching_frequency_hz`、`window_cycles`、`step_cycles`、`start_confirm`、`trend_lookback_cycles`、`long_lookback_cycles`、`end_mode`、`end_confirm`、`threshold_profile`、`verbose` | **11** |
| `[APPROVED]` 参数存在但**取值未冻结** | `min_segment_cycles`（暂定 10） | **1** |
| 合计 | — | **12** |

## 4.5 明确不存在的参数（防止实现时"补参数"）

| 名称 | 状态 | 说明 |
|---|---|---|
| `strict_start` | **不存在** | 2.2.1 曾提议；2.2.2/2.2.3 已删除。子窗口判据固定内部常量 `all3` |
| `start_sub_mode` | **不是用户参数** | `[CODE FACT]` 代码用 `params.get("start_sub_mode", "all3")` 兜底（v3 L124）；固定为 `all3` |
| `subwindow_count` | **不是用户参数** | 内部常量 5（§5.1） |
| `min_segment_s` | **已被取代** | 改用 `min_segment_cycles`（2.2.3 D3） |
| `deviation_threshold` / `end_pp_threshold` / `end_rms_threshold` | **不是用户参数** | 内部固定 0.20 / 0.30 / 0.20（§5.2） |
| `thr_*`（12+ 阈值） | **不是用户参数** | 仅通过 `threshold_profile` 一档切换（§5.4） |
| `time` / `values` / 上传数据 | **不支持** | 数据只来自 `latest_simulation`（§3.3） |

# 5. 内部参数、阈值与索引换算

## 5.1 内部参数（不暴露，但必须实现）

`[APPROVED]` / `[CANDIDATE]` 混合，逐项标注状态：

| 参数 | 值 | 状态 | 依据 / 说明 |
|---|---|---|---|
| `subwindow_count` | **5** | `[CANDIDATE]`（仅验证过 5） | 2.2.3 §5.3；`C_sub = window_cycles/5`（默认 2 周期）；改值会改变盲区边界（D8） |
| `start_sub_mode` | **`"all3"`** | `[APPROVED]`（固化为常量） | `[CODE FACT]` `params.get("start_sub_mode", "all3")`（v3 L124）；all3 比 mean-only 多拦截 200 Hz/1 kHz 幅度调制 |
| 边界修正规则 | `reported = max(raw, previous_valid_end)`；`raw` 原样保留；**无效段不参与** `previous_end` 链 | `[APPROVED]` | `[CODE FACT]` v3 L256–260、v4 `finalize()` L176–180/L204–205；v5 E3 五例验证 |
| `scale_pp`（结束判据基线尺度） | `max(baseline.pp, 1e-12)` | `[CODE FACT]` + `[UNRESOLVED]`（U3） | v3 L182；`pp=0` 时的下限保护未决 |
| `scale`（子窗口离散度尺度） | `max(outer.pp, abs(outer.mean), 1e-12)` | `[APPROVED]` | v3 L73（注意与 `scale_pp` **不同**：尺度中多含 `abs(mean)` 项） |
| 回看下限保护 | `max(base.pp, 1e-12)` / `1e-12`（rms） | `[CODE FACT]` | v3 L138–140、L153–155 |
| 浮点容差 ε | **1e−12 s** | `[CANDIDATE]`（未实验验证） | 2.2.3 §8.1；取值未决 **U18** |

> **区分两组 `scale`**：结束判据用 `scale_pp = max(baseline.pp, 1e-12)`；子窗口离散度用 `scale = max(outer.pp, |outer.mean|, 1e-12)`。实现时**不得**共用同一个函数而漏掉 `|mean|`。

## 5.2 阈值表（唯一正式档 A 组 `default`）

`[APPROVED]` 阈值取值（2.2.3 §5.3/§6；`[CODE FACT]` 与 v3 `PARAMS` L29–54 一致）：

| 阈值 | 值 | 作用对象 | 状态 | 代码行 |
|---|---|---|---|---|
| `thr_step_mean` | **1%** | `step d[0]`（相邻窗口均值变化率） | `[CANDIDATE]`（仅本模型标定） | L36 |
| `thr_step_rms` | **1%** | `step d[1]` | `[CANDIDATE]` | L37 |
| `thr_step_pp` | **5%** | `step d[2]` | `[CANDIDATE]` | L38 |
| `thr_trend_mean` | **2%** | `trend[0]`（与 \(j-N_{trend}\) 比较） | `[CANDIDATE]` | L39 |
| `thr_trend_rms` | **2%** | `trend[1]` | `[CANDIDATE]` | L40 |
| `thr_trend_pp` | **5%** | `trend[2]` | `[CANDIDATE]` | L41 |
| `thr_long_mean` | **2%（与 trend 共用）** | `long[0]`（与 \(j-N_{long}\) 比较） | **`[UNRESOLVED]`（U1）**：结构须分离，数值无分离实验 | L39（复用） |
| `thr_long_rms` | **2%（共用）** | `long[1]` | `[UNRESOLVED]`（U1） | L40（复用） |
| `thr_long_pp` | **5%（共用）** | `long[2]` | `[UNRESOLVED]`（U1） | L41（复用） |
| `thr_sub_mean` | **1%** | `S_mean` | `[APPROVED]`（A 组 default） | L43 |
| `thr_sub_rms` | **2%** | `S_rms` | `[APPROVED]` | L44 |
| `thr_sub_pp` | **5%** | `S_pp` | `[APPROVED]` | L45 |
| `thr_dev` | **0.20**（×`scale_pp`） | 结束判据 `dev_mean` | `[CANDIDATE]` | L48 |
| `thr_dev_pp` | **0.30**（×`scale_pp`） | 结束判据 `dev_pp` | `[CANDIDATE]` | L49 |
| `thr_dev_rms` | **0.20**（×`baseline.rms`） | 结束判据 `dev_rms` | `[CANDIDATE]` | L50 |
| ε | **1e−12 s** | 最小段长比较 | `[CANDIDATE]`（U18） | 无（正式实现新增） |

**结构要求（`[APPROVED]`，2.2.3 §6.4）**：短趋势与长趋势**必须各自独立占用字段**：

```
trend_mean_threshold / trend_rms_threshold / trend_pp_threshold   # 短趋势（N_trend）
long_mean_threshold  / long_rms_threshold  / long_pp_threshold    # 长趋势（N_long）
```

`[CODE FACT]` 现状是**共用一组**：`triple()` 后统一由 `passed()` 用 `thr_trend_*` 判定（v3 L148–169），即 `long` 与 `trend` 用同一组阈值。`[APPROVED]` 正式实现必须分离字段；`[UNRESOLVED]` 长趋势**数值**待 U1（无分离实验，2.2.3 §6.4 允许"先取同值并在文档标注"，但不得宣称已验证）。

**禁止事项**（`[APPROVED]`，2.2.3 §4.4）：

1. **不得**通过"把阈值写进代码默认值"宣称已完成实验验证；
2. 任何阈值变更必须附带新的实测记录（数据 + 算例 + 稳态误拒率 + 过渡误接受率）；
3. **不得**把 B 组实验数据写入正式默认值（§5.4）。

## 5.3 周期参数 → 窗口索引换算（严格整除）

`[APPROVED]`（2.2.3 §4）：

```
N_trend = trend_lookback_cycles / step_cycles        # 短趋势回看步数（窗口数）
N_long  = long_lookback_cycles  / step_cycles        # 长趋势回看步数（窗口数）
C_sub   = window_cycles         / subwindow_count    # 每个子窗口的周期数
L_min   = min_segment_cycles    / f_sw               # 最小有效段长（秒）
```

| # | 规则 | 状态 |
|---|---|---|
| 1 | \(N_{trend}\)、\(N_{long}\) **必须是正整数**；不整除 ⇒ **参数错误**，不允许静默四舍五入 | `[APPROVED]` |
| 2 | 整除性：`trend_lookback_cycles`、`long_lookback_cycles`、`min_segment_cycles`、`window_cycles` 均须被 `step_cycles` 整除；`window_cycles` 还须被 `subwindow_count` 整除 | `[APPROVED]` |
| 3 | `trend` 比较当前窗口与回看基准；**空间归属见 §6.9（U13 未决）**：2.2.3 §4 原写 \(k\) 与 \(k-N_{trend}\)，代码实际是 \(j\) 与 \(j-N_{trend}\)，D2-C3 选定 j 为**候选** | `[CANDIDATE]` |
| 4 | 回看步数不足（\(j < N\) 或 \(k < N\)）时判据结果为 **`None`（不可判定）**；`complete_ok` 要求各判据**严格为 `True`** | `[APPROVED]` |
| 5 | 总窗口数 `< N_{long} + 1` ⇒ **永远无法**满足 `long_ok` ⇒ `status=no_segment`，且报告须写明"数据不足以满足长趋势回看"（**不得**表述为"不存在稳态"） | `[APPROVED]` |
| 6 | **缺失判据不得视为通过**（禁止 v1 的 `long_ok=True` 兜底） | `[APPROVED]` |

默认值对应关系（`step_cycles = 1` 时窗口数 = 周期数）：

| 参数 | 默认（周期） | 内部 \(N\)（窗口） | 依据 |
|---|---|---|---|
| `trend_lookback_cycles` | **5** | 5 | `[CODE FACT]` `span = params["confirm"]`（v3 L166） |
| `long_lookback_cycles` | **20** | 20 | v4 O 算例；真实数据 20↔6.15 ms、40↔7.15 ms、80↔8.75 ms |
| `window_cycles` | **10** | \(W=500\) µs | 全部实验 |
| `step_cycles` | **1** | \(dT=50\) µs | 全部实验 |
| `min_segment_cycles` | **10（暂定）** | \(L_{min}=500\) µs | 代码等价 0.5 ms（v3 L53） |

## 5.4 B 组阈值（`experimental_B`）：只记录，不进入正式接口

`[APPROVED]`（2.2.3 R1/§6）：

| 组 | `S_mean` | `S_rms` | `S_pp` | 名称 | 状态 |
|---|---|---|---|---|---|
| **A 组** | **1%** | **2%** | **5%** | `default` | **唯一正式配置** |
| B 组 | 1.18% | 1.14% | 0.21% | `experimental_B` | `[EXPERIMENTAL]`，不进入接口 |

| 项目 | 值 |
|---|---|
| B 组实测稳态误拒率 | 0.00%（0/68） |
| B 组实测过渡区误接受率 | **8.94%（11/123）** ← **高于** A 组 6.50% |
| 与"C = 稳态 p99×2"的关系 | 数值等价 |

**明确规定**（`[APPROVED]`，逐条强制）：

1. B 组**不得**命名为 `strict`（其 `S_mean = 1.18% > A 组 1%`，**并非所有指标都更严格**）；
2. B 组**不得**被描述为"性能更优"（过渡区误接受率更高）；
3. 正式接口 `threshold_profile` **只接受 `default`**；
4. 将来若要重新开放 B 组，**必须**有新的独立验证（新数据集 + 稳态误拒率 + 过渡误接受率 + ≥2 个新算例）并在文档登记（U9）。

## 5.5 阈值与内部参数的实现纪律

1. 用户**不可**覆盖任何 `thr_*`（§4.5）；`threshold_profile` 是唯一入口且只接受 `default`。
2. `parameters` 回显必须列出**实际生效**的全部阈值（含内部固定值）与 `threshold_profile` 展开结果（§10.4）。
3. 长趋势阈值虽未冻结，**不得**因此跳过 `long_ok` 判定；必须按 U1 未决状态实现为"取与短趋势同值"并在回显中标注 `"frozen": false`。
4. `subwindow_count` 与 `start_sub_mode` 必须作为显式常量出现在回显中（不得依赖 `params.get` 兜底）。
5. `scale` 与 `scale_pp` 必须分开实现（§5.1 提示）。

# 6. 判据与起始检测状态机

## 6.1 起始相邻判据 `step_ok`

`[CODE FACT]`（`m15_2_2_1_3_steady_v3.py:137–146`，`rel()` 见 `m15_2_2_1_2_steady_v2.py:85–87`）：

```python
d_mean = |mean[j] - mean[j-1]| / max(|mean[j]|, |mean[j-1]|, max(pp[j-1], 1e-12))
d_rms  = |rms[j]  - rms[j-1] | / max(|rms[j]| , |rms[j-1]| , 1e-12)
d_pp   = |pp[j]   - pp[j-1]  | / max(|pp[j]|  , |pp[j-1]|  , 1e-12)
step_ok = (d_mean <= 0.01) and (d_rms <= 0.01) and (d_pp <= 0.05)
```

要点：

1. **比较对象是相邻窗口** \(j\) 与 \(j-1\)（**j 空间**列表相邻）；缺失窗口时 \(j-1\) 与几何 \(k-1\) 不同（U13）。
2. 比较是**双向相对变化**（分母含当前值），不是"相对上一窗口的增长率"。
3. 索引 0 的窗口 `d_* = None`、`step_ok = None`（v3 L110–116 初始化）。
4. `rel()` 的分母下限：`floor = max(prev.pp, 1e-12)`（均值项）与 `1e-12`（rms/pp 项）。
5. 判据使用 `<=`（**包含等号**）——阈值边界视为通过。

`[APPROVED]` 数学形式：

\[
d_{mean}(j)=\frac{|\overline{x}_j-\overline{x}_{j-1}|}{\max(|\overline{x}_j|,|\overline{x}_{j-1}|,\max(pp_{j-1},10^{-12}))},\quad
step\_ok(j) = \big[d_{mean}\le 1\%\big]\wedge\big[d_{rms}\le 1\%\big]\wedge\big[d_{pp}\le 5\%\big]
\]

`[CODE FACT]` 真实数据实测（v4 exp4，稳态区 68 窗口）：单步变化 `d_mean / d_rms / d_pp` 最大 **0.074% / 0.069% / 0.046%**；过渡区为 **3%–33%**。故 1%/1%/5% 在该模型上分离度充足（`[EXPERIMENTAL]`，不可外推）。

## 6.2 子窗口判据 `sub_ok`（`all3`）

`[CODE FACT]`（`v3:117–130`）：

```python
sub_ok_mean = (S_mean is not None) and (S_mean <= 0.01)
sub_ok_rms  = (S_rms  is not None) and (S_rms  <= 0.02)
sub_ok_pp   = (S_pp   is not None) and (S_pp   <= 0.05)
mode = params.get("start_sub_mode", "all3")
sub_ok = sub_ok_mean and sub_ok_rms and sub_ok_pp     # all3
```

`[APPROVED]`：

1. 子窗口判据模式固定为 **`all3`**（三项全过），**不提供** `mean` 单指标模式；
2. `S_* = None` ⇒ 对应 `sub_ok_*` 为 `False`（`None <= thr` 为假）⇒ `sub_ok = False`；
3. 阈值固定在 A 组 1%/2%/5%，不随 `threshold_profile` 变化（仅 `default` 一档）；
4. `scale` 三者共用（§2.4）。

`[EXPERIMENTAL]` all3 与 mean-only 对比：all3 多拦截 **200 Hz / 1 kHz** 幅度调制 2 例，且真实稳态区 68 窗口全部通过；但 10 kHz 与 \(C_{sub}\) 同周期时 **两者均失效**（结构性盲区，§14）。

## 6.3 趋势与长趋势判据 `trend_ok` / `long_ok`

`[CODE FACT]`（`v3:148–169`）：

```python
def triple(index, span):
    if index < span:                      # L149–150
        return None                       # 不可判定
    base = windows[index - span]
    return (rel(mean[index], base.mean, max(base.pp, 1e-12)),
            rel(rms[index],  base.rms,  1e-12),
            rel(pp[index],   base.pp,   1e-12))

def passed(t3):
    if t3 is None: return None            # L159–160
    return (t3[0] <= thr_trend_mean and t3[1] <= thr_trend_rms and t3[2] <= thr_trend_pp)

trend = triple(j, N_trend)   # span = params["confirm"]      L166
long  = triple(j, N_long)    # span = params["long_lookback"] L168
```

| 判据 | 回看基准 | 阈值（当前代码） | 状态 |
|---|---|---|---|
| `trend_ok` | \(windows[j-N_{trend}]\)（**j 空间**，D2-C3 候选） | 2% / 2% / 5% | `[CANDIDATE]`（空间）+ `[APPROVED]`（结构） |
| `long_ok` | \(windows[j-N_{long}]\)（**j 空间**，同上） | 2% / 2% / 5%（**与 trend 共用**） | 空间 `[CANDIDATE]`；**数值 `[UNRESOLVED]`（U1）** |

`[APPROVED]` 三条硬语义：

1. **不足回看步数 ⇒ `None`，不是 `True`**（禁止 v1 的 `long_ok=True` 兜底）；
2. `passed(None) = None`，`complete_ok` 要求 `is True`，故不足步数的窗口**不能被接受**；
3. 长趋势是拒绝"缓慢漂移"的唯一手段（`[EXPERIMENTAL]` v4 O：40 A/s 漂移被拆段；≥100 A/s 直接拒绝）。**但** 20 窗口（1 ms）内漂移 1.3% < 2% 时仍会被先接受，故起点可能偏早（§14-2）。

## 6.4 `complete_ok` 的严格 True 语义与三值逻辑

`[CODE FACT]`（`v3:170–175`）：

```python
complete_ok = (step_ok is True) and (sub_ok is True) and (trend_ok is True) and (long_ok is True)
```

`[APPROVED]` **必须使用 `is True` 判定**（不得用 `and` 的隐式真值，也不得用 `!= False`）：

| `step_ok` | `sub_ok` | `trend_ok` | `long_ok` | `complete_ok` | 说明 |
|---|---|---|---|---|---|
| True | True | True | True | **True** | 唯一通过组合 |
| True | True | True | None | False | 长趋势不可判定 ⇒ 不通过 |
| True | True | None | True | False | 短趋势不可判定 ⇒ 不通过 |
| True | None | True | True | False | 子窗口不可判定 ⇒ 不通过 |
| None | … | … | … | False | 首窗口无相邻比较 ⇒ 不通过 |
| False | 任意 | 任意 | 任意 | False | 任一判据假 ⇒ 不通过 |

由此得到两条推论（`[APPROVED]`）：

1. \(\text{complete\_ok} \Rightarrow step\_ok \wedge sub\_ok \wedge trend\_ok \wedge long\_ok\)；
2. **`complete_ok=True` 蕴含 `step_ok=True`**，但反向不成立；`step_ok` 只用于计数与起点回溯，**不能**代替 `complete_ok`。

## 6.5 起始检测状态机

`[CODE FACT]` 代码（`detect()`，`v3:208–293`；`detect_v4()` L54–120 判定逻辑相同）：

```python
if not in_steady:
    if window["step_ok"] is True:            # L231
        run += 1                             # L232
        if run == 1: ok_start = index        # L233–234  → k0
    elif window["step_ok"] is False:         # L235
        run = 0; ok_start = None; cand = None   # L236–238
    if window["complete_ok"] and cand is None:
        cand = index                         # L240–241  → k_cand
    if run >= params["confirm"] and window["complete_ok"]:   # L243
        accept = index                       # L245 → A
        first = max(ok_start or 0, accept - params["confirm"])  # L246–247
        raw_start = windows[first]["t0"]     # L248
```

`[APPROVED]` 语义定义（与代码等价的规范表述）：

| 量 | 规范定义 | 备注 |
|---|---|---|
| `run`（\(R\)） | 自 `k0` 起**连续** `step_ok is True` 的窗口计数 | `step_ok is None`（首窗口/不可比较）时**既不增加也不清零**（代码 L231/L235 只处理 `True`/`False`） |
| `k0`（`ok_start`） | 本连续序列中第一个 `step_ok is True` 的窗口 | `run == 1` 时设定 |
| `k_cand`（`cand`） | 本连续序列中**首个** `complete_ok is True` 的窗口 | 段结束后重置；`cand is None` 才赋值，故为"首个" |
| 接受条件 | \(R \ge C\) **且** 当前窗口 `complete_ok is True` | 两者必须同时成立 |
| \(A\)（`accept`） | 满足接受条件时正在遍历的窗口 | — |
| `first` | \(\max(k0,\ A - C)\)（**j 空间**） | `k0 is None` 时代码用 `0`（L246），因 \(R \ge C \ge 1\) 时 `k0` 必非空，该兜底不应触发 |
| `raw_steady_start` | \(t_0(first)\) | 未经边界修正 |
| `steady_start` | \(\max(raw\_steady\_start,\ previous\_valid\_end)\) | 见 §8.1 |

**状态转移表（`[APPROVED]`，与代码一致）**：

| 当前状态 | 事件 | 动作 | 次态 |
|---|---|---|---|
| 空闲 | `step_ok is True` 且 `run==0` | `run=1`、`k0=this` | 空闲（计数中） |
| 空闲 | `step_ok is True` 且 `run>0` | `run+=1` | 空闲（计数中） |
| 空闲 | `step_ok is False` | `run=0`、`k0=None`、`k_cand=None` | 空闲（复位） |
| 空闲 | `step_ok is None` | 不计数、不清零 | 空闲 |
| 空闲 | `complete_ok is True` 且 `k_cand is None` | `k_cand=this` | 空闲 |
| 空闲 | `run>=C` 且 `complete_ok is True` | 建立段、`A=this`、`first=max(k0, A-C)` | 段内 |
| 段内 | `incompatible` 为假 | `end_run=0` | 段内 |
| 段内 | `incompatible` 为真 | `end_run+=1` | 段内 / 结束（见 §7） |

**强制约束**（`[APPROVED]`）：

1. 接受时**必须同时**满足计数与 `complete_ok`；只满足计数不得接受。
2. 建段后 `run=0`、`k0=None`、`k_cand=None`（代码 L289–291），防止旧状态泄漏到下一段。
3. `k_cand` 只在**本段检测序列内**产生；不得使用上一段的 `k_cand`。
4. 逻辑上 \(k0 \le k_{cand} \le A\)；`k_cand` 可以早于、等于或晚于 `first`，**不得**强制 \(k_{cand} = first\)（v4 §4.5 结论保留）。
5. `[UNRESOLVED]` `k_cand` 与 `first` 的真实取值依赖缺失窗口语义（U13），本文件不做断言。

## 6.6 起始窗口数量 \(N_{segment}\)

`[CANDIDATE]`（v4 §4.4 结论，2.2.3 未覆盖，属补充公式）：

\[
N_{segment} = A_j - first_j + 1
\]

在**无缺失窗口**的连续序列中：

| 情形 | \(N_{segment}\) | 说明 |
|---|---|---|
| \(R = C\) | \(C\) | 回溯被 \(k0\) 截断：\(first = \max(k0, A-C)\) 且 \(k0 = A-C+1\) ⇒ 窗口数 \(C\) |
| \(R > C\) | \(C+1\) | `first = A-C`，起点比 \(k0\) 更早一格（含 `step_ok=None` 的首窗口） |

**禁止**（`[UNRESOLVED]`，U13）：

\[
R = A_k - k0_k + 1
\]

作为**通用**公式——只在无缺失窗口时成立；有缺口时 \(R\) 是状态机计数、\(A_k-k0_k+1\) 是几何窗口数，二者不等。`R` 是计数，**不是索引差**，不得用于时间换算。

## 6.7 缺失窗口语义（U13，未决）

`[CODE FACT]` 现状（v4 §5.1 结论，与代码一致）：

1. 无法计算的窗口**不进入** `windows` 列表（`build_windows()` L96–100）；
2. 起始/结束循环遍历的是**有效窗口列表**（`for index, window in enumerate(windows)`）；
3. 因此旧代码**无法感知**几何缺口，`run` / `end_run` **不会**因为几何窗口缺失而清零；
4. 后果：一次"连续"计数可能跨过真实的时间缺口，`first` / `first_bad` / `last_good` 的 `j` 位置与几何位置发生偏移。

**该行为不得自动视为正确**（`[UNRESOLVED]`）。

`[USER DECISION]` **D2-C3 只裁定了趋势回看空间（§6.9），未裁定缺口是否打断状态机**。以下两项仍由 **U13** 决定：

### 6.7.1 起始检测（`[CANDIDATE]`，U13 未决）

1. 缺失窗口打断当前连续检测序列；
2. `run` 清零；
3. `k_cand` 清空；
4. 不允许跨缺口延续之前的 `k0`；
5. 缺口之后**第一个**满足 `step_ok=True` 的窗口才能建立新的 `k0`；
6. 若缺口后第一个可计算窗口 `step_ok=False`，则不能建立新段。

### 6.7.2 结束检测（`[CANDIDATE]`，U13 未决）

1. 缺失窗口打断当前连续不兼容序列；
2. `end_run` 清零；
3. 缺失窗口**不得**计为兼容或不兼容；
4. 缺口之后必须重新建立连续不兼容序列（`first_bad` 取新序列首窗）。

### 6.7.3 示例（`[CANDIDATE]`）

| 几何 \(k\) | 可计算 | `step_ok` |
|---:|---|---|
| 100 | 是 | True |
| 101 | 是 | True |
| 102 | 是 | True |
| 103 | **否** | — |
| 104 | 是 | False |
| 105 | 是 | True |
| 106 | 是 | True |

候选方案下：\(k{=}103\) 打断旧序列；\(k{=}104\) 虽可计算但**不**建立新 `k0`；\(k{=}105\) 建立新 `k0`；\(k{=}106\) 继续。**可计算 ≠ 符合起始判据**。

`[APPROVED]` 无论 U13 如何决策，以下五条恒成立（v4 §14.3 保留）：

1. 缺失窗口**不得**被当作兼容窗口；
2. **不得**被当作不兼容窗口；
3. **不得**被计入有效窗口数量；
4. **不得**被当作 `complete_ok=True`；
5. **不得**被当作 `end_mode_compatible=True`。

## 6.8 趋势回看的缺失基准（U13 第二子问题）

当回看目标窗口**本身缺失**时，两种候选处理（`[UNRESOLVED]`，U13）：

| 方案 | 处理 | 后果 |
|---|---|---|
| 缺口感知（几何空间） | 目标几何窗口缺失 ⇒ 该判据 `None`（不可判定）⇒ 不通过 | 保守，可能漏检 |
| 序列回看（j 空间） | 直接取 `windows[j-N]`，其真实时间跨度可能被拉长 | 保持代码行为，判据语义随时间漂移 |

**禁止**：把缺失基准当作"通过"或"任意替代窗口"。

## 6.9 趋势回看空间（三层并列，不得混淆）

本节按 D2-C3 要求，把三件事**分开写**，任何一处引用都必须指明是哪一层。

### 第 1 层：当前代码事实 `[CODE FACT]`

```python
trend = triple(index, params["confirm"])        # v3 L166 → windows[j - 5]
long  = triple(index, params["long_lookback"])  # v3 L168 → windows[j - 20]
```

回看基准为 **`windows[j - N]`（有效序列空间，j 空间）**；`index` 是 `enumerate(windows)` 的列表下标，**不是几何 \(k\)**。缺失窗口会使回看的真实时间跨度变长。

### 第 2 层：本次用户选定的候选方案 `[USER DECISION]`（D2-C3）

> **候选方案**：保留 **j 空间**回看 `windows[j - N_trend]` / `windows[j - N_long]`。
>
> 该方案**尚未冻结**，最终由 **U13** 决定。在 U13 决策前，实现**不得**把 j 空间写成冻结结论，也不得据此宣称缺失窗口场景已定义。

选择该候选的已知代价（必须随文档披露）：

1. 回看的时间跨度随缺口数量变化，阈值语义在缺口场景下不稳定；
2. 与 2.2.3 §4 规则 3 的 k 空间冻结口径**直接冲突**（见第 3 层与 §17-C3）；
3. 需要额外的诊断量（j↔k 映射）才能让用户复核，而该输出本身是未决项 **U14**。

### 第 3 层：2.2.3 原冻结口径与冲突登记 `[UNRESOLVED]`

2.2.3 §4 规则 3 原文：**"`trend` 比较 `k` 与 `k − N_trend`；`long` 比较 `k` 与 `k − N_long`"**（k 空间）。

| 项目 | 2.2.3（k 空间） | 代码事实（j 空间） | D2-C3 候选（j 空间） |
|---|---|---|---|
| 基准选取 | \(k - N\) | \(j - N\) | \(j - N\) |
| 缺失目标窗口 | 未定义（需 U13） | 无感知，取到更早窗口 | 未定义（需 U13） |
| 时间跨度 | 固定 \(N\cdot dT\) | 随缺口变化 | 随缺口变化 |
| 状态 | `[APPROVED]`（原冻结） | `[CODE FACT]` | `[CANDIDATE]` |

**冲突处理（D2 明确要求）**：本文件**不静默覆盖** 2.2.3；该冲突以 **C3** 登记于 §1.4/§17，并且：

1. 在 U13 决策前，**任何**实现都不得把两种口径中的任一种写成"最终冻结"；
2. 若 U13 最终选 k 空间，则 D2-C3 的 j 候选作废，需回改本文件；
3. 若 U13 最终选 j 空间，则 2.2.3 §4 规则 3 必须在联合冻结依据中同步修订（该修订需再次获得用户授权）。

# 7. 结束检测：判据与状态机

## 7.1 结束判据 `incompatible()`（五种 `end_mode`）

`[CODE FACT]` 逐行核对 `m15_2_2_1_3_steady_v3.py:178–206`：

```python
def incompatible(window, params, baseline):
    mode = params["end_mode"]
    scale_pp = max(baseline["pp"], 1e-12)          # L182
    dev_mean = abs(window["mean"] - baseline["mean"])   # L183
    dev_pp   = abs(window["pp"]   - baseline["pp"])     # L184
    dev_rms  = abs(window["rms"]  - baseline["rms"])    # L185

    if mode == "step":                    # L187–188
        return window["step_ok"] is not True
    if mode == "step+sub":                # L190–191
        return (window["step_ok"] is not True) or (not window["sub_ok"])
    if mode == "deviation":               # L193–194
        return dev_mean > params["thr_dev"] * scale_pp
    if mode == "deviation+pp":            # L196–198
        return (dev_mean > params["thr_dev"] * scale_pp
                or dev_pp > params["thr_dev_pp"] * scale_pp)
    if mode == "deviation+rms+pp":        # L200–203
        return (dev_mean > params["thr_dev"] * scale_pp
                or dev_pp   > params["thr_dev_pp"] * scale_pp
                or dev_rms  > params["thr_dev_rms"] * max(baseline["rms"], 1e-12))
    raise ValueError("未知 end_mode: %s" % mode)   # L205
```

`[APPROVED]` 五种模式完整定义（逐字对应 2.2.3 §12.1）：

| `end_mode` | 不兼容（⇒ `incompatible = True`）条件 | 使用的判据 | 备注 |
|---|---|---|---|
| `step` | `step_ok is not True` | **起始相邻判据** | 语义混用：用起始判据判结束 |
| `step+sub` | `step_ok is not True` **或** `sub_ok` 为假 | 起始相邻 + 子窗口 | 同上，更敏感 |
| `deviation` | \(\|mean - baseline.mean\| > 0.20\times scale\_pp\) | 均值偏离 | 对"均值不变、纹波变化"无效 |
| **`deviation+pp`（默认）** | 上式 **或** \(\|pp - baseline.pp\| > 0.30\times scale\_pp\) | 均值偏离 + pp 偏离 | v4 U/V 正确；W 短扰动靠 `end_confirm` 抑制 |
| `deviation+rms+pp` | 上式 **或** \(\|rms - baseline.rms\| > 0.20\times\max(baseline.rms,10^{-12})\) | 均值 + pp + rms 偏离 | 本组用例与 `deviation+pp` 等价 |

**必须同时满足的语义约束（`[APPROVED]`）**：

1. **基线 `baseline` 是接受窗口 \(A\) 的单点指标**（`baseline_mean/rms/pp`），**不是**段内均值/中位数；缓慢基线漂移会使判据始终以 \(A\) 时刻为参考（U2 未决）。
2. 三种 `deviation*` 均为**严格 `>`**，**无 ε 容差**（是否引入容差为 **U4**）。
3. `step` / `step+sub` 使用 `is not True`：即 `step_ok is None` 也被视为不兼容。
4. 未知 `end_mode` **必须抛错**（不得回退默认值）。
5. `scale_pp` 与 `max(baseline.rms, 1e-12)` 是**两个不同的分母**，不得混用。
6. `baseline.pp = 0` 时 `scale_pp = 1e-12`，任何微小偏离立即触发不兼容（下限保护 U3 未决）。

`[APPROVED]` 两个必须区分的关系（v4 §3.3 结论保留）：

\[
step\_ok \ne end\_mode\_compatible
\]

- `end_mode_compatible := \neg\,incompatible(window, end\_mode)`；
- 只在 `end_mode ∈ {step, step+sub}` 时与 `step_ok` 相关；在 `deviation*` 模式下**完全不引用** `step_ok`；
- 因此 `last_good` **不得**用 `step_ok` 判定（§7.4）。

`[EXPERIMENTAL]` 模式选择依据（v4 U/V/W/A–T）：

| 现象 | `deviation` | `step` / `step+sub` | `deviation+pp` |
|---|---|---|---|
| 均值阶跃 | 检出 | 检出 | 检出 |
| 均值不变、`pp` 3→8 A | **漏检**（1 段不结束） | 视幅度 | **检出**（偏离 167%） |
| 短扰动（5–500 µs） | 较稳 | 敏感 / 产生伪段 | 靠 `end_confirm=20` 抑制（存在位置敏感性） |
| 缓慢漂移 40 A/s | 依赖长趋势 | 敏感 | 拆段（配合长趋势） |

## 7.2 结束状态机与 `end_run` 触发

`[CODE FACT]`（`v3:295–316`）：

```python
if not incompatible(window, params, cur["baseline"]):   # L295
    end_run = 0                                         # L296
    continue
end_run += 1                                            # L299
if end_run >= params["end_confirm"]:                    # L301
    first_bad = index - end_run + 1                     # L303
    last_good = max(cur["accept_idx"], first_bad - 1)   # L304
    cur["end_idx"] = first_bad                          # L306
    cur["end"] = windows[last_good]["t1"]               # L307
    cur["end_confirmed"] = True                         # L308
    cur["end_confirm_windows"] = end_run                # L309
```

`[APPROVED]` 触发条件与字段：

| 量 | 定义 | 备注 |
|---|---|---|
| `end_run` | 连续 `incompatible=True` 的窗口计数 | 任一兼容窗口立即清零（L296） |
| 触发 | \(end\_run \ge E_c\)（**含等号**） | 默认 \(E_c = 20\) ⇒ 需连续 20 个不兼容窗口 |
| `confirm_k`（`confirm_window_idx`） | 触发时正在遍历的窗口（`index`） | `[CODE FACT]` v4 L134 |
| `first_bad` | `index - end_run + 1`（本次生效序列首窗） | 与"历史上第一个不兼容窗口"**不同**（§7.3） |
| `last_good` | 代码：`max(A_j, first_bad_j - 1)` | **不做兼容性检查、不向前搜索**（候选见 §7.4） |
| `end_time` | \(t_1(last\_good)\) | 未确认结束时为 `None`（§9.2） |
| `end_detection_confirmed_at` | \(t_1(confirm_k)\) | `[CODE FACT]` v4 L142（原名 `detection_confirmed_at`，2.2.3 D7 改名） |

`[APPROVED]`：`end_confirm = 20`、`dT = 50 µs` 时，连续无缺口情形下结束确认延迟约为 \(20\times50\ \mu s = 1\ ms\)。该数值**只是索引跨度对应的时间**，不得直接当作所有缺口场景下的确认时延（§9.3）。

## 7.3 `first_bad` 的语义区分（必须区分两种）

| 概念 | 定义 | 用途 |
|---|---|---|
| 历史首个不兼容窗口 | 整个检测过程中**第一次**出现 `incompatible=True` 的窗口 | 仅用于诊断（若需要），不得作为结束边界 |
| `first_bad`（生效首窗） | **最终达到确认条件**的那段连续不兼容序列的首窗 | 计算 `last_good` / `end_time` |

二者不等的三种典型原因（`[APPROVED]` 逻辑推理，非实验）：

1. 较早的不兼容序列被后续兼容窗口打断（`end_run` 清零）；
2. 较早的不兼容序列被缺失窗口打断（若 U13 采纳"缺口清零"）；
3. 序列长度不足 \(E_c\)。

`[CANDIDATE]` 若需对外暴露该历史量，建议命名 `confirmed_first_bad_k`（仅在 U13 决策后定义，且属 U12 诊断量范围）。

### 7.3.1 必须补充的静态用例（`[CANDIDATE]`，非验收结果）

| 用例 | 序列 | 要验证的问题 |
|---|---|---|
| A 连续不兼容 | 兼容 → 不兼容 ×3 →（触发） | `first_bad` / `confirm_k` / `last_good` 的基本映射 |
| B 不兼容被缺口打断 | 兼容 → 不兼容 → **缺失** → 不兼容 ×2 | 缺口是否清零 `end_run`（U13） |
| C 缺口后恢复兼容 | 兼容 → 不兼容 → **缺失** → 兼容 → 不兼容 ×3 | `first_bad` 取哪一段 |
| D 序列中出现兼容窗口 | 兼容 → 不兼容 ×2 → 兼容 → 不兼容 ×3 | 计数必须从 0 重新开始 |
| E 缺口紧邻边界 | `first_bad - 1` 为缺失窗口 | `last_good` 不得等于缺失窗口（U15） |
| F 无缺口基线 | 全部连续可计算 | 与代码逐字段一致（回归） |

## 7.4 `last_good`：代码事实、候选定义与冲突（U15）

### 第 1 层：代码事实 `[CODE FACT]`

```python
last_good = max(cur["accept_idx"], first_bad - 1)   # v3 L304 / v4 L131
cur["end"] = windows[last_good]["t1"]               # v3 L307 / v4 L136
```

- 取的是**不兼容序列前一个位置**，并被钳制到接受窗口 \(A\)；
- **不做任何兼容性检查**：`first_bad - 1` 即使是缺失窗口（`j` 空间跨越缺口）或本身不兼容窗口，代码也直接采用；
- 全程为 **j 空间**运算。

### 第 2 层：候选定义 `[CANDIDATE]`（D2-C4，方向保留，未冻结）

> **候选**：`last_good_k` 是"最终确认结束的那段不兼容序列**开始之前**，最近一个**存在**且满足当前 `end_mode` 兼容性（`end_mode_compatible = True`）的窗口"，且**不得早于** \(A\)；若在 \([A,\ first\_bad-1]\) 范围内不存在兼容窗口，则取 \(A\) 本身（需 U15 确认该兜底）。

形式化（j 空间搜索、再映射到 k）：

\[
last\_good_j=\max\{\,j \le first\_bad_j-1 \ \big|\ j \text{ 存在} \wedge end\_mode\_compatible(j)=True\,\},\quad \text{且 } last\_good_j \ge A_j
\]

必须满足的四条（v4 §7.4 保留）：

1. 该窗口**确实存在**（跳过缺失窗口）；
2. 按**当前** `end_mode` 判定为兼容（不得用 `step_ok`）；
3. 位于最终确认的不兼容序列之前；
4. 不得早于 \(A\)。

**明确禁止**（`[APPROVED]`）：不得简单以 `first_bad_j - 1` 作为 `last_good`；不得用 `step_ok` 代替 `end_mode_compatible`。

### 第 3 层：差异登记（`[UNRESOLVED]`，U15 未决）

| 维度 | 2.2.3 §3.3 表述 | 代码事实 | D2-C4 候选 |
|---|---|---|---|
| 判据 | 未规定（只写 `last_good = max(A, first_bad−1)`） | 无兼容检查 | `end_mode_compatible=True` |
| 搜索方向 | 无 | 只取前一格 | 向前搜索至多到 \(A\) |
| 缺失窗口 | 未定义 | 会把缺失位置当作 `last_good`（`t1` 仍可算） | 跳过缺失，继续向前 |
| 与 `step_ok` | 未规定 | 不引用 | 明确不引用 |
| 状态 | `[APPROVED]`（原冻结表述） | `[CODE FACT]` | `[CANDIDATE]`（C4） |

**结论一致性要求**：D2-C4 只确定"保留 v4 的方向"，**不构成冻结**。在 U15 决策前：

- 实现**不得**把候选写成正式定义；
- 文档、报告、测试期望值都不得预设候选输出（尤其 `end_time` 的取值）；
- 与 2.2.3 的差异必须以 **C4** 形式保留在联合冻结依据中。

## 7.5 U15 的决策内容（必须一次性决定）

`[UNRESOLVED]` U15 必须同时回答下列 6 问，缺一不可（v4 §16.2 保留）：

1. `last_good` 使用什么**兼容性判据**（`end_mode_compatible` / `step_ok` / 其他）；
2. 是否允许**向前搜索**（`first_bad-1` 不兼容时继续向前）；
3. 搜索下界是否**不得早于** \(A\)；
4. 是否与"最终确认的不兼容序列"**绑定**（而非历史上的首个不兼容窗口）；
5. 搜索范围内**没有兼容窗口**时如何兜底（取 \(A\) / 判该段无效 / 其他）；
6. 所有 5 种 `end_mode` 是否采用**同一套**边界定义。

**决策所需的对比实验（U15 决策依据，本轮未做）**：

| 对比项 | 内容 |
|---|---|
| 旧代码输出 | `last_good = max(A, first_bad−1)` 的 `end_time` |
| 候选输出 | 向前搜索的 `end_time` |
| 多模式覆盖 | 5 种 `end_mode` 各跑一遍 |
| 缺口前后 | 含缺失窗口与不含缺失窗口两组 |
| 影响量 | `end_time`、结束确认时间差、段长、`segment_count`、`valid` 判定 |

**与 U13 的依赖关系**：`last_good` 的搜索在缺口场景下依赖"缺失窗口如何处理"；U15 的答案必须与 U13 的答案相容，不得单独冻结（见 §13.5 依赖图）。

## 7.6 缺口场景示意（**构造示例，非实验证据**）

以下示例仅用于说明"代码事实"与"候选定义"的差别，**不是**任何实验的输出，不得作为验收期望值引用。

设定：\(E_c = 3\)（示例取值，非默认 20）、\(dT\) 固定、几何窗口 \(k = 305..314\)，其中 \(k=311\) **缺失**（不可计算），其余可计算。

| 几何 \(k\) | 存在 | `end_mode_compatible` | 备注 |
|---:|---|---|---|
| 305 | 是 | True | \(A\)（示例接受窗口） |
| 310 | 是 | True | 最后一个兼容 |
| 311 | **否** | — | 缺失 |
| 312 | 是 | False | 生效不兼容序列首窗 ⇒ `first_bad_k = 312` |
| 313 | 是 | False | — |
| 314 | 是 | False | 达到 \(E_c=3\) ⇒ `confirm_k = 314` |

两种算法在此示例上的差别：

| 算法 | `last_good` | `end_time` | 说明 |
|---|---|---|---|
| 代码事实（`max(A_j, first_bad_j - 1)`） | `j` 空间的前一格；因 311 缺失，`j` 与 `k` 已错位，取到的几何位置**可能是 312 之前的某个存在窗口** | 由实际取到的 `j` 决定 | 不做兼容检查，**可能落到不兼容窗口或错位窗口** |
| 候选（向前搜索兼容窗口） | `k = 310`（跳过 311） | \(t_1(310)\) | 语义自洽，但需 U15 批准 |

由此可算出（示例）：

\[
end\_detection\_confirmed\_at - end\_time = (confirm_k - last\_good_k)\cdot dT = (314 - 310)\cdot dT = 4\cdot dT
\]

而 \(E_c\cdot dT = 3\cdot dT\)。**两者不等**——这正是 §9.3 通式存在的理由：只要 `last_good` 相对 `first_bad` 前移（缺口 / 向前搜索 / 钳制到 \(A\)），差值与 `end_confirm·dT` 就会脱钩。

## 7.7 结束检测的强制不变量

`[APPROVED]` 无论 U13/U15 如何决策，以下不变式必须成立（可作为单元测试断言）：

| # | 不变式 | 依据 |
|---|---|---|
| 1 | \(last\_good \le first\_bad - 1\) 且 \(last\_good \ge A\) | §7.4 |
| 2 | \(confirm\_k \ge first\_bad\) | 触发序列长度 ≥ \(E_c\) ≥ 1 |
| 3 | `end_confirmed = False` ⇒ `end_time = None` 且 `end_detection_confirmed_at = None` | §9.2 |
| 4 | `end_confirmed = True` ⇒ `end_time`、`end_detection_confirmed_at` 均非 `None` | §9.2 |
| 5 | `end_time > steady_start`（有效段；无效段由 §8.2 判定） | 段长必须为正 |
| 6 | \(end\_detection\_confirmed\_at \ge end\_time\) | 确认时刻不可能早于估计边界 |
| 7 | 相邻有效段不重叠：\(steady\_start_{i+1} \ge end\_time_i\) | §8.1 边界钳制 + §8.3 重叠检查 |
| 8 | 缺失窗口不参与任何"兼容 / 不兼容"判定 | §6.7 |

> 不变式 6 是**通式**结论：\(confirm\_k \ge last\_good\) 恒成立，故时间差非负；但**不得**把它写成"恒等于 `end_confirm·dT`"。

# 8. 段边界修正、最小段长与多段处理

## 8.1 起点边界修正与 `previous_valid_end`

`[CODE FACT]`（`v3:250–260`；`v4 finalize() L176–180`）：

```python
previous_end = None
for old in reversed(segments):
    if old.get("end_confirmed"):        # 只取已确认结束的段
        previous_end = old["end"]
        break

reported = raw_start
adjusted = False
if previous_end is not None and reported < previous_end:   # 钳制
    reported = previous_end
    adjusted = True
```

`[APPROVED]` 规范定义：

\[
steady\_start=\max(raw\_steady\_start,\ previous\_valid\_end),\qquad boundary\_adjust\_s=steady\_start-raw\_steady\_start\ \ge 0
\]

| 规则 | 内容 | 状态 |
|---|---|---|
| 1 | **只允许推迟起点，不允许提前**（故 `boundary_adjust_s ≥ 0`） | `[APPROVED]` |
| 2 | `raw_steady_start` **必须原样保留**在输出中（诊断字段） | `[APPROVED]` |
| 3 | `previous_valid_end` **只使用上一段"已确认结束"的 `end_time`** | `[APPROVED]` |
| 4 | **未确认结束的段不得伪造**已确认结束时间 | `[APPROVED]` |
| 5 | **无效段（`rejected`）不参与** `previous_end` 链 | `[APPROVED]`（`[CODE FACT]` v4 L204–205 仅在 `valid` 时更新） |
| 6 | 边界修正**不得修改** `detected_at`、`detection_confirmed_at`、`baseline_*` | `[APPROVED]` |
| 7 | 未确认结束段与后续段的冲突处理策略 | **`[UNRESOLVED]`（U17，见 §8.3）** |

**已知后果（`[APPROVED]` 声明）**：无钳制时 \(estimated\_end\_time = steady\_start + W\) 并非恒成立；当 `first = A - C` 时 `end_time` 与 `steady_start` 的关系取决于回溯深度（2.2.1 差异 8 保留）。文档必须提示"不要据 `steady_start + W` 推断结束"。

## 8.2 最小有效段长与浮点容差 ε

`[APPROVED]` 定义（2.2.3 §8.1）：

```
L_min = min_segment_cycles / f_sw           # 秒
segment_length = end_time - steady_start    # 有效段长（仅已确认结束时；未确认时见下）
无效判定：segment_length < L_min - ε   ⇒ valid = False（给 invalid_reason）
有效判定：segment_length >= L_min - ε  ⇒ valid = True
ε = 1e-12 s（候选值，取自 2.2.3；取值未决 U18）
```

| 规则 | 内容 | 状态 |
|---|---|---|
| 1 | 段长基于**最终输出的段边界**计算，**不得**用"有效窗口数量 × dT"推断 | `[APPROVED]` |
| 2 | **等于最小长度视为有效**（`>= L_min - ε`） | `[APPROVED]` |
| 3 | ε 的单位是**秒**，不随数据跨度缩放；`ε/dT = 2e−8`、`ε/数据跨度 = 1e−10` | `[APPROVED]` |
| 4 | 自检：`ε ≤ min(dT, L_min) × 1e−6`（默认参数上界 \(5\times10^{-11}\) > \(10^{-12}\) ✅） | `[APPROVED]` |
| 5 | ε 的具体取值 | `[UNRESOLVED]`（**U18**） |
| 6 | `min_segment_cycles` 最终取值 | `[UNRESOLVED]`（**U8**） |
| 7 | 是否强制 `min_segment_cycles ≥ window_cycles` | `[UNRESOLVED]`（2.2.1 §9-5 建议强制；未采纳为冻结） |

`[CODE FACT]` 代码现状与之的差异（必须实现时修正）：

```python
segment["length"] = end_time - segment["reported_steady_start"]   # v3 L326
segment["valid"]  = segment["length"] >= params["min_segment_s"]   # v3 L327（无容差）
```

| 差异 | 代码 | 规范 |
|---|---|---|
| 单位 | 绝对时间 `min_segment_s = 0.0005`（L53） | 周期数 `min_segment_cycles` |
| 容差 | **无**（严格 `>=`） | `>= L_min − ε` |
| 未确认结束时 | `end_time = data_end` 参与长度（L322） | 长度用 `end_time or data_end`（D1 口径，§9.4） |

### 8.2.1 四个边界测试案例 T1–T4（`[APPROVED]` 设计，`[EXPERIMENTAL]` 未实跑）

`f_sw = 20000 Hz`、`min_segment_cycles = 10` ⇒ \(L_{min} = 5.000000000000\times10^{-4}\) s。

| 案例 | \(L\) 取值 | `L < L_min − ε`？ | 期望判定 |
|---|---|---|---|
| **T1 恰好等于**（浮点表示为 `0.0004999999999999996`） | ≈ \(L_{min}\) | 否（差 \(4\times10^{-19}\) ≪ ε） | **有效**（修复 v5 E3 的 C2） |
| T2 小 0.5ε | \(L_{min} - 5\times10^{-13}\) | 否 | **有效** |
| T3 小 2ε | \(L_{min} - 2\times10^{-12}\) | 是 | **无效** |
| T4 略大于 | \(L_{min} + 5\times10^{-13}\) | 否 | **有效** |

`[EXPERIMENTAL]` 唯一"结果会变"的位置：上游文档所称 **v5 E3** 的 **C2** 案例（\(0.0055-0.0050=0.0004999999999999996\)，原判"无效"）在 ε 规则下变为**有效**，实现评审需单独签字确认。

### 8.2.2 `min_segment_cycles` 冻结前必须补充的证据（V1–V4，2.2.3 §8.3）

| # | 需补充证据 | 目的 |
|---|---|---|
| V1 | 真实数据上 `min_segment_cycles ∈ {5, 10, 20, 40}` 扫描，统计段数与被剔除段数 | 判断 10 是否误剔真实短稳态或放过碎片段 |
| V2 | `window_cycles ∈ {10, 20}` 时同比例调整 `min_segment_cycles` | 确认是否需"≥ 1 个窗口"硬约束 |
| V3 | 慢漂移算例（40 A/s）在 4 个取值下的段数与边界修正次数 | 验证分段行为稳定 |
| V4 | ε=1e−12 s 的 T1–T4 实测（当前仅解析推导） | 确认容差有效且不掩盖真实短段 |

**在上述证据补齐前**：`min_segment_cycles` 在签名注释、docstring、`parameters` 回显中都**必须**标注"暂定 / 未冻结"。

## 8.3 多段检测与区间重叠处理（D2-C6：截断后者 + warning）

### 8.3.1 两个状态机独立（`[APPROVED]`）

起始判据（`step_ok`/`sub_ok`/`trend_ok`/`long_ok`）与结束判据（`incompatible`）**不同源**，因此必然出现：

1. 起始判据已失效，但结束判据仍兼容 ⇒ 段继续；
2. 起始判据重新满足，但上一段**尚未确认结束** ⇒ 潜在重叠；
3. 上一段未确认结束，后一段已达接受条件。

**不得假定两个状态机同步。**

### 8.3.2 已定策略（`[USER DECISION]` D2-C6）

> **重叠处理保留：截断后者 + warning。**

六项**强制**要求（缺一不可）：

| # | 强制要求 | 规范内容 |
|---|---|---|
| 1 | **后一段起点如何截断** | 后一段 `steady_start` 提升为前一段的结束边界（与前段 `end_time` 对齐），且**只允许推迟**、不得提前；`raw_steady_start` 原样保留，`boundary_adjusted = True`、`boundary_adjust_s = 截断量` |
| 2 | **截断后必须重新检查最小段长** | 用截断后的 `steady_start` 与 `end_time` 重算 `segment_length`，并按 §8.2 的 `>= L_min − ε` 重判 `valid`（**不得**沿用截断前的判定结果） |
| 3 | **截断后不满足最小段长** | 该段**不进入** `segments`，转入 `rejected_segments`，并带 `invalid_reason`（原因须写明"重叠截断后短于最小段长"及实际长度/阈值） |
| 4 | **warning 记录** | 必须写入 `warnings`，至少包含：前段序号、后段序号、截断量（s）、截断后是否有效 |
| 5 | **禁止静默截断** | 任何截断都必须同时满足：`boundary_adjusted=True`、`boundary_adjust_s>0`、`warnings` 有对应条目；三者缺一即视为实现缺陷 |
| 6 | **不改变前段** | 截断只作用于**后者**；前段的 `end_time`/`end_confirmed`/`end_detection_confirmed_at` 不得被回改 |

### 8.3.3 旧资料未充分定义、必须作为待确认子项的 5 点（`[UNRESOLVED]`，U17）

| # | 待确认子项 | 现状 |
|---|---|---|
| 1 | 前段**未确认结束**（`end_time=None`）时，"前段结束边界"取什么 | 2.2.3/2.2.2 未定义；候选：取 `end_detection_confirmed_at`？`data_end`？不允许截断？**未决** |
| 2 | 截断是否触发**前段**的 `segment_count` 变化或状态变更 | 未定义；候选：不变 |
| 3 | 截断后 `segment_duration_s` / `duration_to_data_end_s` 的**重算顺序**（先截断再算，还是算完再改） | 未定义；候选：先截断再派生 |
| 4 | `rejected_segments` 中是否需要记录**被丢弃前的原始边界** | 未定义；候选：需要（`raw_steady_start` + 原 `end_time`） |
| 5 | 若截断后**两段仍重叠**（内部缺陷） | 未定义；候选：视为实现缺陷，全部报错并 `status=error` |

**上述 5 点不得由实现自行编造**；在 U17 决策前，实现只能覆盖"前段已确认结束"的情形，其余情形必须**拒绝执行**并给出明确提示（`[IMPLEMENTATION BLOCKED]`）。

### 8.3.4 与 v4 的表述差异（C6 登记）

| 版本 | 表述 |
|---|---|
| 2.2.3 §11-12 | 修正后仍重叠 ⇒ 视为内部缺陷：截断后者 + `warnings` 记录 |
| v4 §10.3 | **不得**只写"截断后者"，必须明确 8 项细节；U17 决策前属实现阻塞项 |
| **v5（本文件）** | 保留"截断后者 + warning"为**已定策略**（D2-C6），同时保留 v4 提出的 8 项细节要求，并把其中资料不足的 5 点列为 U17 待确认子项 |

## 8.4 段长与段的派生量

`[APPROVED]`（结合 D1，详见 §9.4）：

```
segment_length      = (end_time if end_confirmed else data_end) - steady_start
segment_duration_s  = segment_length                    # D1 口径：(end_time if end_confirmed else data_end) − steady_start
duration_to_data_end_s = data_end - steady_start        # 始终可算
```

| 派生量 | 定义 | 空值 / 边界 |
|---|---|---|
| `segment_duration_s` | 已确认：`end_time − steady_start`；未确认：`data_end − steady_start` | 未确认时**不是**"已确认的稳态持续时间"（§9.4） |
| `duration_to_data_end_s` | `data_end − steady_start` | 始终可算 |
| 有效性判定输入 | `end_time if end_confirmed else data_end` 减去 `steady_start` | 与 §8.2 一致（`[CODE FACT]` v3 L322 同样用 `data_end`） |

**禁止**：把 `data_end` 写入 `end_time`；用 `segment_duration_s` 同时表达"稳态长度"和"到数据末尾时长"（后者一律读 `duration_to_data_end_s`）。

## 8.5 多段输出的顺序与计数

| 规则 | 内容 | 状态 |
|---|---|---|
| 1 | `segments` 按 `steady_start` **时间升序** | `[APPROVED]` |
| 2 | `segment_index` **0 基**，且**只对有效段**连续编号 | `[APPROVED]` |
| 3 | `segment_count` = 有效段数量，**不含** `rejected_segments` | `[APPROVED]` |
| 4 | `rejected_segments` 独立容器，按被剔除顺序排列，各项带 `valid=False` + `invalid_reason` | `[APPROVED]` |
| 5 | 无效段**不进入** `segments`（避免使用者误当有效段） | `[APPROVED]` |
| 6 | 段数上限 | 无显式上限；受 `N/dt` 与最小段长约束（性能提示见 §3.5） |
| 7 | 自动合并相邻段 | **不做**（D 类第 4 项） |
| 8 | 段号在 `rejected` 与 `segments` 之间是否共享编号空间 | `[UNRESOLVED]`（U17 子项） |

# 9. 时间字段语义与时间差公式

## 9.1 起始相关字段（4 个）

`[APPROVED]`（2.2.3 §3.2）：

| 字段 | 定义 | 单位 | 空值语义 | `[CODE FACT]` 对应 |
|---|---|---|---|---|
| `candidate_start` | \(t_0(k_{cand})\)：本段首个 `complete_ok=True` 窗口的起点 | s | 无段时该段不存在 | `windows[cand]["t0"]`（v3 L264） |
| `steady_start` | \(\max(t_0(first),\ previous\_valid\_end)\)：起始确认 + 边界修正后的起点 | s | — | `reported_steady_start`（v3 L271） |
| `detected_at` | \(t_0(A)\)：接受窗口**起点** | s | — | `windows[accept]["t0"]`（v3 L268） |
| `detection_confirmed_at` | \(t_1(A)\)：接受窗口**终点** | s | — | `windows[accept]["t1"]`（v3 `detected_window_end`；v1 曾用此值作 `detected_at`） |

`[APPROVED]` 关系式（**连续网格下恒成立**）：

\[
detection\_confirmed\_at - detected\_at = W
\]

**禁止**把两者混为一个时间点（v1 的 `detected_at = t1` 口径已废止）。

## 9.2 结束相关字段（3 个）

`[APPROVED]`（2.2.3 §3.3）：

| 字段 | 定义 | 单位 | 未确认结束时 | `[CODE FACT]` 对应 |
|---|---|---|---|---|
| `end_time` | \(t_1(last\_good)\)：估计的段结束边界 | s | **必须 `None`** | `cur["end"]`（v3 L307） |
| `end_detection_confirmed_at` | \(t_1(confirm_k)\)：算法能宣布结束的时刻 | s | **必须 `None`** | v4 `detection_confirmed_at`（L142，D7 改名） |
| `end_confirmed` | 是否达到 \(end\_run \ge E_c\) | bool | **`False`** | `cur["end_confirmed"]`（v3 L308） |

**强制**（`[APPROVED]`）：

1. 未确认结束时三者必须满足 `end_time = None`、`end_detection_confirmed_at = None`、`end_confirmed = False`；
2. **禁止**用 `data_end` 写入 `end_time`；
3. `end_confirmed = True` 时三者关系由 §9.3 通式约束。

## 9.3 结束确认时间差：通式与条件等价式（D2-C5，修订 2.2.3 §3.4）

`[USER DECISION]` **通式（唯一无条件成立的公式）**：

\[
\boxed{\ end\_detection\_confirmed\_at - end\_time = (confirm_k - last\_good_k)\cdot dT\ }
\]

`[APPROVED]` **条件等价式**：仅当下列 4 个条件**全部**成立时，才可简化为 \(E_c\cdot dT\)：

| # | 适用条件 | 说明 |
|---|---|---|
| 1 | 窗口几何网格**连续**（\(t_0(k)=data\_start+k\,dT\) 且步长恒定） | 若网格非均匀，必须直接用时间戳相减 |
| 2 | 确认序列区间内**无缺失窗口** | 有缺口时 `j` 与 `k` 错位，差值不再等于索引差 × \(dT\) |
| 3 | \(last\_good_k = first\_bad_k - 1\) | 即边界恰好前一格：若发生向前搜索，或钳制到 \(A\)，或前一格缺失，则不成立 |
| 4 | \(confirm_k - first\_bad_k + 1 = E_c\) | 即触发序列长度恰为 \(E_c\)（无缺口、无中断） |

四条件全部成立时：

\[
end\_detection\_confirmed\_at - end\_time = E_c \cdot dT \qquad(\text{例：}20\times50\,\mu s = 1\,ms)
\]

**禁止**（`[APPROVED]`）：

1. 不得把 \(E_c\cdot dT\) 作为**无条件**恒等式（2.2.3 §3.4 的原有"保留"式已被 D2-C5 修订为条件式）；
2. 不得把窗口长度 \(W\) 加到差值上（旧错误表述 \((E_c-1)\cdot dT + W\) 已于 M15.2.2.1.6 删除）；
3. 网格非均匀时必须用 \(t_1(confirm_k) - t_1(last\_good_k)\) 直接相减。

**与"真实事件时刻"的关系**（`[APPROVED]`，M15.2.2.1.6 结论保留）：

\[
t\_confirmed - t\_actual\_event = (confirm_k - last\_good_k)\cdot dT + est\_err,\qquad est\_err \in (-dT,\ 0]
\]

`est_err` 的来源是事件相位：估计边界取到最后兼容窗口的终点，故一般略早于真实事件；实测 `est_err ∈ [−40 µs, 0]`（8 相位 × 3 种 \(E_c\)，24/24 检出，§13.3）。

## 9.4 两个 duration 字段（D1 人工裁定）

`[USER DECISION]` **D1**：

> `segment_duration_s = data_end − steady_start`（未确认结束时）
> 同时保留 `duration_to_data_end_s = data_end − steady_start`

`[APPROVED]` 完整定义：

| 字段 | 已确认结束（`end_confirmed=True`） | 未确认结束（`end_confirmed=False`） |
|---|---|---|
| `segment_duration_s` | `end_time − steady_start` | **`data_end − steady_start`** |
| `duration_to_data_end_s` | `data_end − steady_start` | `data_end − steady_start` |

**必须连同结果一起说明的语义（D1 强制）**：

1. `duration_to_data_end_s` 表示**截至数据末端的观测长度**；
2. **未确认结束时，它（以及此时的 `segment_duration_s`）不代表已经确认的稳态持续时间**；
3. 未确认结束的段必须同时输出 `end_confirmed=false`，使用者必须据此降低置信度；
4. 不得用该长度反推"稳态在数据末端结束"。

`[APPROVED]` 该裁定同时关闭 2.2.2 §9-10 的旧未决项（"未确认结束时 `segment_duration_s` 的口径"），并**覆盖 v4 §12.3 的 `None` 方案**。登记于 §17-C1。

`[APPROVED]` 示例（数值为构造，非实验）：

| 情形 | `steady_start` | `end_time` | `data_end` | `end_confirmed` | `segment_duration_s` | `duration_to_data_end_s` |
|---|---|---|---|---|---|---|
| 已确认结束 | 0.002 | 0.008 | 0.010 | True | **0.006** | 0.008 |
| 未确认结束 | 0.006 | `None` | 0.010 | False | **0.004** | 0.004 |

## 9.5 真实数据端到端期望值（回归基准）

`[EXPERIMENTAL]` 依据 `results\latest_simulation.json`（`run_20261104_220410_30dec9`）在默认参数下的历史结果：

| 项 | 期望值 | 来源 |
|---|---|---|
| `model_name` | 双向DCDC | `latest_simulation["model_name"]` |
| `channel_index` | 0 | 参数 |
| `data_point_count` | 5587 | 2.2.1 §7.1 |
| 数据时间范围 | 0.000000 ~ 0.010000 s | 同上 |
| 窗口数 | 191 | 同上 |
| `segment_count` | **1** | 2.2.3 §10/P6 |
| `candidate_start` | 历史报告未记录该字段的具体数值；**不得臆造**（实现时按 \(t_0(k_{cand})\) 计算并与 `steady_start` 一并记录） | 2.2.3 §10（仅给字段定义） |
| `steady_start` | **0.006150 s** | 2.2.3 §14-6 |
| `detected_at` | **0.006400 s** | 同上 |
| `detection_confirmed_at` | **0.006900 s** | 同上（= `detected_at` + \(W\)） |
| `end_confirmed` | **False** | 同上（数据末端未确认结束） |
| `end_time` | `None` | §9.2 |
| `end_detection_confirmed_at` | `None` | §9.2 |
| `segment_duration_s` | **0.003850 s** | D1：\(0.010000 - 0.006150\) |
| `duration_to_data_end_s` | **0.003850 s** | 同上 |
| `status` | `ok` | §11 |

**注意**：以上 `steady_start / detected_at / detection_confirmed_at` 是**旧实验结果**，用于回归对照；若 U13/U15 决策改变缺口/边界定义，允许出现差异，但必须逐项说明原因（§16 验收规则）。

## 9.6 浮点比较与测试断言规则

`[APPROVED]` **禁止**使用不合理的浮点严格相等作为时间公式的验收方式。

对**固定窗口网格**（实现已改为乘法形式）：

```python
import math
assert math.isclose(
    end_detection_confirmed_at - end_time,
    (confirm_k - last_good_k) * dT,
    rel_tol=1e-9, abs_tol=1e-12,
)
```

对**使用实际窗口时间戳**的实现（缺口 / 非均匀网格）：

```python
assert math.isclose(
    end_detection_confirmed_at - end_time,
    t1_confirm - t1_last_good,
    rel_tol=1e-9, abs_tol=1e-12,
)
```

| 规则 | 内容 |
|---|---|
| 1 | 时间量一律 `math.isclose(..., rel_tol=1e-9, abs_tol=1e-12)`，不得 `==` |
| 2 | 段长比较用 §8.2 的 `>= L_min − ε` 语义（ε 与测试容差是两个不同概念，不得混用） |
| 3 | 断言必须指明所用公式属于"通式"还是"条件等价式"，并断言适用条件 |
| 4 | `0.0005` 的浮点表示是 `0.0004999999999999996`（差值 \(4\times10^{-19}\)），任何"恰好等于"的严格比较都会误判 |

# 10. 完整输出 schema

本节给出**可直接用于实现**的结构定义。返回给客户端的是文本（`-> str`），但内部 dict 必须严格按本节字段组织，且文本报告必须逐项渲染这些字段（不得只渲染部分）。

## 10.1 顶层字段（12 项必需）

`[APPROVED]`（2.2.3 §10.2 原样继承 + D6 补全类型/空值/来源）：

| # | 字段 | 类型 | 必需 | 空值语义 | 计算来源 |
|---|---|---|---|---|---|
| 1 | `model_name` | str | 是 | 可能为 `"unknown"` | `latest_simulation["model_name"]`；缺失时 `"unknown"` |
| 2 | `channel_index` | int | 是 | — | 参数回显 |
| 3 | `source_kind` | str | 是 | `None` = 旧数据无来源标记 | `latest_simulation["source_kind"]`（`simulate`/`restore`/`load`） |
| 4 | `source_run_id` | str | 是 | `None` = 未记录 | `latest_simulation["source_run_id"]` |
| 5 | `data_point_count` | int | 是 | — | `len(time)` |
| 6 | `switching_frequency_hz` | float | 是 | — | 参数回显 |
| 7 | `parameters` | dict | 是 | — | 实际生效参数，见 §10.4 |
| 8 | `segment_count` | int | 是 | — | `len(segments)`（**不含** `rejected_segments`） |
| 9 | `segments` | list[dict] | 是 | 空列表 | §10.2 结构，按时间升序 |
| 10 | `rejected_segments` | list[dict] | **是** | 空列表 | §10.3 结构（**必需容器**，不得降级为可选扩展） |
| 11 | `status` | str | 是 | — | `ok` / `no_data` / `no_segment` / `error`（§11） |
| 12 | `warnings` | list[str] | 是 | 空列表 | §10.5 |

`[CANDIDATE]` **建议附加（可选，未冻结）**：

| 字段 | 类型 | 说明 |
|---|---|---|
| `window_count` | int | 有效窗口数（一般 = 191） |
| `window_count_geometric` | int | 几何窗口数（缺失时 > 有效数） |
| `dT_s` / `W_s` | float | 步长 / 窗口长度（秒） |
| `sampling_uniform` | bool | 采样是否均匀（`False` 时 `warnings` 必有提示） |
| `message` | str \| None | 面向用户的补充说明（**字段名未定，见 §11.2 / U19**） |
| `error` | dict \| None | 结构化错误（同上） |

## 10.2 每段字段（13 项必需 + 5 项诊断）

`[APPROVED]` 必需字段（冻结，源自 2.2.3 §10.1 + D6 补充）：

| # | 字段 | 类型 | 单位 | 必需 | 空值语义 | 计算来源 |
|---|---|---|---|---|---|---|
| 1 | `segment_index` | int | — | 是 | — | **0 基**有效段序号 |
| 2 | `candidate_start` | float | s | 是 | — | \(t_0(k_{cand})\) |
| 3 | `steady_start` | float | s | 是 | — | §8.1 修正后起点 |
| 4 | `detected_at` | float | s | 是 | — | \(t_0(A)\) |
| 5 | `detection_confirmed_at` | float | s | 是 | — | \(t_1(A)\)（= `detected_at` + \(W\)） |
| 6 | `end_time` | float \| None | s | 是 | `None` = **未确认结束** | \(t_1(last\_good)\) |
| 7 | `end_detection_confirmed_at` | float \| None | s | 是 | `None` = **未确认结束** | \(t_1(confirm_k)\) |
| 8 | `end_confirmed` | bool | — | 是 | — | \(end\_run \ge E_c\) |
| 9 | `segment_duration_s` | float | s | 是 | — | §9.4（D1 口径） |
| 10 | `duration_to_data_end_s` | float | s | 是 | — | `data_end − steady_start` |
| 11 | `baseline_mean` | float | 通道单位 | 是 | — | 接受窗口 \(A\) 的 `mean`（梯形） |
| 12 | `baseline_rms` | float | 通道单位 | 是 | — | \(A\) 的 `rms` |
| 13 | `baseline_pp` | float | 通道单位 | 是 | — | \(A\) 的 `pp` |

`[APPROVED]` 诊断字段（字段名冻结；是否对外输出见 U12/U14）：

| # | 字段 | 类型 | 单位 | 必需 | 含义 | 计算来源 |
|---|---|---|---|---|---|---|
| 14 | `raw_steady_start` | float | s | **是**（诊断但必输出） | 未修正起点 | \(t_0(first)\) |
| 15 | `boundary_adjusted` | bool | — | 是 | 是否发生钳制/截断 | §8.1 / §8.3 |
| 16 | `boundary_adjust_s` | float | s | 是 | `steady_start − raw_steady_start`（≥0） | 同上 |
| 17 | `window_indices` | dict | — | 是 | 索引映射，**必须标注 j/k 空间**（见下） | 状态机内部量 |
| 18 | `invalid_reason` | str \| None | — | **否**（仅 `rejected_segments` 项必需） | 无效原因 | §8.2 / §8.3 |

`window_indices` 结构（`[APPROVED]` 字段名；`[UNRESOLVED]` 是否全部对外披露 = U14）：

```python
"window_indices": {
    "space": "j",                 # 明确声明空间，避免混用；若同时给 k，用 "both"
    "candidate_j": int,
    "start_j": int,               # first
    "accept_j": int,              # A
    "end_j": int | None,          # first_bad
    "confirm_j": int | None,      # confirm_k
    "last_good_j": int | None,
    # 若 space == "both"，另附同名 *_k 字段（由 windows[j]["k"] 映射）
}
```

**关于 U12 / U14 的区分（D5 强制，二者不得合并）**：

| 编号 | 问题 | 影响字段 |
|---|---|---|
| **U12** | 是否对外输出**真实 `R`（run 计数）、`k_cand`** 等起点检测**内部诊断量** | `window_indices.candidate_j`、新增 `run_at_accept`、`k0_k` 等 |
| **U14** | 是否对外输出 **j/k 索引映射**（即同时披露两种空间） | `window_indices.space`、`*_k` 系列字段 |

两者是**不同问题**：U12 问"是否披露内部计数量"，U14 问"是否披露双空间映射"。不得互相引用为同一未决项。

## 10.3 `rejected_segments`（必需容器）

`[APPROVED]` 结构（每项）：

| 字段 | 类型 | 必需 | 含义 |
|---|---|---|---|
| `rejected_index` | int | 是 | 被剔除顺序号（0 基） |
| `valid` | bool | 是 | **恒为 `False`** |
| `invalid_reason` | str | **是** | 非空原因文本（见下表） |
| `raw_steady_start` | float | 是 | 未修正起点（保留原值，供诊断） |
| `steady_start` | float | 是 | 修正/截断后的起点（判定所用） |
| `end_time` | float \| None | 是 | 当时使用的结束边界（未确认结束时为 `None`） |
| `end_confirmed` | bool | 是 | 结束是否已确认 |
| `segment_length` | float | 是 | 判定所用的长度（s） |
| `min_length` | float | 是 | 当时的 \(L_{min}\)（s） |
| `epsilon` | float | 是 | 当时使用的 ε（s） |
| `candidate_start` | float | 是 | \(t_0(k_{cand})\) |
| `source_segment_ordinal` | int | 是 | 在**原始段序列**中的序号（便于对账） |

`[APPROVED]` `invalid_reason` 的规范取值（文本可扩展，但含义固定）：

| 情形 | 原因文本（示例） | `[CODE FACT]` 代码来源 |
|---|---|---|
| 负长度 | `负长度（reported > end）` | v4 L185 |
| 短于最小段长 | `长度 0.000300 s < 最小 0.000500 s` | v4 L187 |
| 重叠截断后过短 | `重叠截断后长度 0.000200 s < 最小 0.000500 s` | §8.3（新增，需 U17 确认细节） |
| 截断后重叠仍存在 | `内部缺陷：截断后仍重叠` | §8.3（U17） |

**强制**：

1. `rejected_segments` **必须**存在于顶层（空列表也必须有该键）；
2. 被剔除段**不得**出现在 `segments` 中；
3. 每条**必须**有 `invalid_reason`（不得为空字符串）；
4. 文本报告必须渲染"已剔除 M 个无效短段"，且 M = `len(rejected_segments)`。

## 10.4 `parameters` 回显结构

`[APPROVED]` 必须回显**实际生效**的全部参数（不得只回显用户输入部分）：

```python
"parameters": {
    # 1) 12 个用户参数（原值回显）
    "channel_index": 0,
    "switching_frequency_hz": 20000.0,
    "window_cycles": 10,
    "step_cycles": 1,
    "start_confirm": 5,
    "trend_lookback_cycles": 5,
    "long_lookback_cycles": 20,
    "min_segment_cycles": 10,
    "end_mode": "deviation+pp",
    "end_confirm": 20,
    "threshold_profile": "default",
    "verbose": False,

    # 2) 派生时间量
    "dT_s": 5e-05, "W_s": 0.0005, "T_s": 5e-05,
    "N_trend": 5, "N_long": 20, "C_sub": 2, "L_min_s": 0.0005,

    # 3) 内部固定参数（显式，不得依赖兜底）
    "subwindow_count": 5,
    "start_sub_mode": "all3",
    "epsilon_s": 1e-12,

    # 4) 生效阈值（A 组 default 展开）
    "thr_step": {"mean": 0.01, "rms": 0.01, "pp": 0.05},
    "thr_trend": {"mean": 0.02, "rms": 0.02, "pp": 0.05},
    "thr_long": {"mean": 0.02, "rms": 0.02, "pp": 0.05},
    "thr_sub": {"mean": 0.01, "rms": 0.02, "pp": 0.05},
    "thr_dev": 0.20, "thr_dev_pp": 0.30, "thr_dev_rms": 0.20,

    # 5) 冻结状态标记（强制，防止把暂定值当已批准）
    "frozen": {
        "min_segment_cycles": False,     # U8 未决
        "epsilon_s": False,              # U18 未决
        "thr_long": False,               # U1 未决
        "thr_step": False,               # 仅本模型标定
        "thr_trend": False,              # 仅本模型标定
        "thr_dev": False, "thr_dev_pp": False, "thr_dev_rms": False,
        "subwindow_count": False,         # 仅验证过 5
        "其余用户参数": True,
    },
}
```

**强制**：`frozen` 标记为**必需**；任何未冻结项必须显式为 `False`（2.2.3 §14-9 要求 `min_segment_cycles` 带 `frozen:false`）。

## 10.5 `warnings` 结构与必含条目

`[APPROVED]` `warnings` 为 `list[str]`，**空列表也必须存在**。以下条目在对应条件下**必须**出现：

| # | 触发条件 | 必含提示（语义，措辞可调） |
|---|---|---|
| 1 | 采样非均匀 | 「非均匀采样，已按真实时间加权」 |
| 2 | 存在未确认结束的段 | 「未确认结束：`end_time=None` 表示当前数据内未观察到结束，不代表稳态在数据末端终止」 |
| 3 | 使用了 `min_segment_cycles`（恒真） | 「`min_segment_cycles` 为暂定值，尚未冻结（U8）」 |
| 4 | 长趋势阈值未冻结（恒真） | 「长趋势阈值取与短趋势同值，未经分离验证（U1）」 |
| 5 | 阈值仅本模型标定（恒真） | 「阈值基于 −3 A / pp≈3.1 A / 20 kHz 标定，换模型须重新标定」 |
| 6 | 存在 10 kHz 类低频振荡风险时 | 「10 kHz 与 100 µs 子窗口同周期存在结构性盲区」 |
| 7 | 发生重叠截断 | 「段 i 与段 i+1 重叠 X s，已截断后者（Y s）」 |
| 8 | 存在被剔除段 | 「已剔除 M 个无效短段（详见 rejected_segments）」 |
| 9 | 位置敏感性相关（`end_confirm ≤ 20` 且存在短扰动场景） | 「`end_confirm=20` 对 500 µs 级短扰动存在位置敏感性」 |
| 10 | 数据长度接近最小值（窗口数 ≈ \(N_{long}\)+1） | 「数据跨度接近长趋势回看下限，结果稳定性下降」 |

## 10.6 结构总览（实现骨架）

```python
{
  "model_name": "双向DCDC",
  "channel_index": 0,
  "source_kind": "restore",
  "source_run_id": "run_20261104_220410_30dec9",
  "data_point_count": 5587,
  "switching_frequency_hz": 20000.0,
  "parameters": { ... 见 §10.4 ... },
  "segment_count": 1,
  "segments": [
    {
      "segment_index": 0,
      "candidate_start": 0.00610,          # 示例值，回归以 §9.5 为准
      "steady_start": 0.006150,
      "detected_at": 0.006400,
      "detection_confirmed_at": 0.006900,
      "end_time": None,
      "end_detection_confirmed_at": None,
      "end_confirmed": False,
      "segment_duration_s": 0.003850,
      "duration_to_data_end_s": 0.003850,
      "baseline_mean": -2.9912,
      "baseline_rms": 3.1234,
      "baseline_pp": 3.1060,
      "raw_steady_start": 0.006150,
      "boundary_adjusted": False,
      "boundary_adjust_s": 0.0,
      "window_indices": {"space": "j", "candidate_j": 121, "start_j": 123,
                          "accept_j": 128, "end_j": None, "confirm_j": None,
                          "last_good_j": None}
    }
  ],
  "rejected_segments": [],
  "status": "ok",
  "warnings": ["未确认结束：…", "min_segment_cycles 为暂定值…"]
}
```

> `candidate_j` / `accept_j` 等为**示意值**，仅表示结构；数值以真实回归（§9.5）为准，不得作为验收期望值。

## 10.7 字段一致性约束（实现自检）

| # | 约束 |
|---|---|
| 1 | `segment_count == len(segments)` |
| 2 | 每个 `segments[i]["segment_index"] == i`（0 基连续） |
| 3 | `end_confirmed is False` ⇒ `end_time is None and end_detection_confirmed_at is None` |
| 4 | `end_confirmed is True` ⇒ 两者均非 `None` 且 `end_detection_confirmed_at >= end_time` |
| 5 | `duration_to_data_end_s == data_end − steady_start`（误差 ≤ 1e−12） |
| 6 | `segment_duration_s == (end_time if end_confirmed else data_end) − steady_start` |
| 7 | `boundary_adjust_s == steady_start − raw_steady_start >= 0` |
| 8 | 所有 `rejected_segments[j]["valid"] is False` 且 `invalid_reason != ""` |
| 9 | `parameters.frozen` 必存在且含 `min_segment_cycles` / `epsilon_s` / `thr_long` 三个 `False` |
| 10 | `warnings` 至少含第 3、4、5 条恒真提示（§10.5） |

# 11. `status`、`message` 与异常语义

## 11.1 `status` 枚举（4 值，冻结）

`[APPROVED]`（2.2.3 §10.2 + v4 §13.2 收敛为 4 值）：

| `status` | 含义 | 允许的配套情况 |
|---|---|---|
| `ok` | 成功完成检测 | 至少 1 个有效段；存在被剔除段也为 `ok` |
| `no_data` | 没有可用于检测的数据 | `latest_simulation is None` / `time` 为空 / 点数不足 |
| `no_segment` | 数据有效，但**未检出**符合要求的稳态段 | 含"数据不足"（跨度 < 1 窗口、窗口数 ≤ \(N_{long}\)） |
| `error` | 检测无法正常完成 | 参数错误、数据错误（重复/倒序时间戳）、运行期异常 |

`[APPROVED]` **判定优先级（自上而下，命中即停）**：

1. 运行期异常 ⇒ `error`
2. 无数据 ⇒ `no_data`
3. 参数/输入非法 ⇒ `error`
4. 数据跨度或窗口数不足、未检出稳态 ⇒ `no_segment`
5. 其余 ⇒ `ok`

`[APPROVED]` 明确：`segment_count = 0` 时 `status` **必须**为 `no_segment`（不得为 `ok`）；`status = ok` 时 `segment_count ≥ 1`（v4 §13.2 语义保留）。

## 11.2 `status` 与文本 `message` / 错误前缀的关系（C2 处理）

**冲突背景**：v4 要求"参数错误、数据错误、运行错误不能仅依靠一段自由文本判断"，但未定义承载文本的字段名；2.2.3 §11 又规定了文本前缀（`参数错误：` / `检测失败：`）。二者需要一个确定性映射。

`[APPROVED]` **不得删除旧有错误前缀**。映射规则如下：

| 通道 | 内容 | 规则 |
|---|---|---|
| `status` | 4 值枚举 | 机读主状态；**不承载细节** |
| `warnings` | 提示列表 | 不影响 `status` |
| **文本报告首部** | 人读信息 | 必须包含 `status` 与原因；错误路径必须以规定前缀开头 |
| **错误前缀** | `参数错误：` / `检测失败：` | 错误路径**必须**保留；`no_data` / `no_segment` 使用中性提示（无前缀） |

`[UNRESOLVED]` **U19（新增未决项）**：承载文本的结构化字段名未定。候选项：

| 候选 | 说明 |
|---|---|
| `message: str \| None` | 单一文本字段，`status != ok` 时非空 |
| `error: {code, message}` | 结构化错误码 + 文本 |
| 不引入字段 | 文本仅出现在 `-> str` 报告里，dict 只给 `status` |

**在 U19 决策前**：实现**必须**满足以下最低要求（不依赖字段名选择）：

1. `status` 恒存在且取值合法；
2. 文本报告在错误路径以 `参数错误：` 或 `检测失败：` 开头（2.2.3 §7.2/§11-15）；
3. 不得一部分路径返回 dict、另一部分路径返回无 schema 的纯字符串（v4 §13.3 要求保留）；
4. 若引入 `message`/`error`，必须在 `parameters` 之外**新增**，不得复用已有字段语义。

## 11.3 十五种情形处理表（`[APPROVED]`，2.2.3 §11 原样继承 + D6 补全）

| # | 情形 | `status` | 前缀 | 处理 / 文本 |
|---|---|---|---|---|
| 1 | 无仿真数据（`latest_simulation is None`） | `no_data` | 无 | 「没有可分析的仿真数据，请先调用 simulate_model 或 load_simulation_run。」 |
| 2 | `channel_index` 越界（`<0` 或 `≥` 通道数） | `error` | `参数错误：` | 「通道索引无效。当前共有 N 个输出通道，有效索引为 0～N−1。」 |
| 3 | `Time`/`Values` 长度不一致 | `error` | `参数错误：` | 「数据长度不一致：时间序列 X 点，通道 Y 点。」 |
| 4 | 时间戳重复 / 倒序 | `error` | `参数错误：` | 「时间戳重复或倒序：… → …」（**禁止静默跳过**） |
| 5 | 采样非均匀 | `ok` | 无 | 正常计算；`warnings` 加「非均匀采样，已按真实时间加权」 |
| 6 | 数据跨度 < 1 个窗口 | `no_segment` | 无 | 「数据跨度 X s 小于一个分析窗口 Y s。」 |
| 7 | 窗口数 ≤ \(N_{long}\) | `no_segment` | 无 | 「窗口数 N ≤ long_lookback 窗口数 M，长趋势判据不可判定（数据不足）。」 |
| 8 | 未检出稳态 | `no_segment` | 无 | 「未检测到满足判据的稳态区间。」+ 放宽参数建议 |
| 9 | 检出 1 个区间 | `ok` | 无 | 正常输出 |
| 10 | 检出多个区间 | `ok` | 无 | 全部输出（升序）+ 重叠自检 |
| 11 | 修正后过短 | `ok` | 无 | 进 `rejected_segments`；文本「已剔除 M 个无效短段」 |
| 12 | 修正后仍重叠 | `ok` | 无 | 截断后者 + `warnings` **明确记录**（禁止静默，§8.3） |
| 13 | 末段未确认结束 | `ok` | 无 | `end_time=None`、`end_detection_confirmed_at=None`、`end_confirmed=False`、`duration_to_data_end_s` 有效 |
| 14 | 参数非法（类型/范围/NaN/∞/不可整除/枚举非法） | `error` | `参数错误：` | 见 §12 全部 16 条 |
| 15 | 运行期异常 | `error` | `检测失败：` | 「检测失败：`<type>: <msg>`」，**不向客户端抛栈** |

**补充说明**：

1. 情形 1 的文本与既有措辞保持兼容，但**增加 `load_simulation_run`**（该工具也能填充数据）；
2. 情形 6/7 的 `no_segment` **必须**区分"数据不足"与"确实无稳态"，不得混为一谈；
3. 情形 11/12/13 均为 `ok`（检测本身成功），细节靠 `rejected_segments` / `warnings` / 段字段表达。

## 11.4 异常捕获与转换纪律

`[APPROVED]`（2.2.1 §5 补充原则 + 2.2.3 §11-15）：

| 层 | 抛错 / 捕获 | 说明 |
|---|---|---|
| 1–8 层（纯函数） | **抛** `ValueError` 等异常 | 便于单元测试；错误信息含参数名/实际值/约束 |
| 9 层（工具包装） | **捕获全部异常**并转为文本 | 格式：`检测失败：<type>: <msg>`；不打印 stderr、不写日志文件 |
| 参数校验失败 | 统一转换，不进入检测 | 文本前缀固定 `参数错误：`；**不进入**任何窗口计算 |

**强制**：

1. 工具层**永不**向 MCP 客户端抛栈；
2. 同一非法输入每次必须得到**相同**错误文本（校验顺序固定，§12.1）；
3. 检测过程中的**部分失败**不得静默丢弃（某窗口指标为 `None` 必须进入缺失窗口语义，不得被跳过当成通过）；
4. 异常消息可含参数名与实际值，但不得包含敏感信息。

# 12. 参数与输入校验（16 条，固定顺序）

## 12.1 校验清单（`[APPROVED]`，按序执行，**首个失败即返回，不开始检测**）

| # | 检查对象 | 约束 | 错误文本（示例，须含参数名 + 实际值 + 约束） |
|---|---|---|---|
| 1 | `channel_index` | **非负整数**（拒绝 bool），且 `0 ≤ x < len(values)` | 「channel_index 必须为非负整数且小于通道数 N（当前 N=1）。」 |
| 2 | `switching_frequency_hz` | **`> 0` 且有限**（非 NaN / 非 ±Inf，拒绝 bool） | 「switching_frequency_hz 必须为大于 0 的有限数值。」 |
| 3 | `window_cycles` | **正整数**（拒绝 bool），`≥ 2` | 「window_cycles 必须为 ≥ 2 的正整数。」 |
| 4 | `step_cycles` | **正整数**（拒绝 bool），`1 ≤ x ≤ window_cycles` | 「step_cycles 必须为 1～window_cycles 的正整数。」 |
| 5 | `start_confirm` | **正整数**（拒绝 bool），`≥ 1` | 「start_confirm 必须为 ≥ 1 的正整数。」 |
| 6 | `end_confirm` | **正整数**（拒绝 bool），`≥ 1` | 「end_confirm 必须为 ≥ 1 的正整数。」 |
| 7 | `subwindow_count`（内部常量，仍校验） | **正整数** `≥ 2` | 「subwindow_count 必须为 ≥ 2 的正整数。」 |
| 8 | **子窗口整除（R3）** | `window_cycles % subwindow_count == 0` | 「window_cycles(10) 必须能被 subwindow_count(5) 整除；当前不可整除，且不允许浮点子窗口周期或静默取整。」 |

| 9 | `trend_lookback_cycles` | **正整数**（拒绝 bool），且**能被 `step_cycles` 整除** | 「trend_lookback_cycles 必须为能被 step_cycles 整除的正整数。」 |
| 10 | `long_lookback_cycles` | **正整数**（拒绝 bool），且**能被 `step_cycles` 整除** | 「long_lookback_cycles 必须为能被 step_cycles 整除的正整数。」 |
| 11 | `end_mode` | 仅接受 **5 个已定义枚举值** | 「end_mode 非法：'xxx'。合法值为：deviation / step / step+sub / deviation+pp / deviation+rms+pp。」 |
| 12 | `threshold_profile` | **只接受 `default`**（R1） | 「threshold_profile 当前仅支持 default（B 组 'experimental_B' 不开放）。」 |
| 13 | `min_segment_cycles` | **正整数**（拒绝 bool），`≥ 1`（是否强制 `≥ window_cycles` 未决） | 「min_segment_cycles 必须为 ≥ 1 的正整数。」 |
| 14 | `verbose` | **严格 bool**（`isinstance(x, bool)`；int 0/1 也拒绝） | 「verbose 必须为布尔值。」 |
| 15 | 时间数组 | 严格递增、有限、与 values 等长、点数 ≥ 2 | 「时间戳重复或倒序：… → …」/「数据长度不一致：时间序列 X 点，通道 Y 点。」 |
| 16 | ε 自检 | `ε ≤ min(dT, L_min) × 1e−6` | 「内部容差 ε 与步长量级不匹配（ε=…, dT=…, L_min=…）」 |

**顺序不可调整的理由**（`[APPROVED]`）：先校验"数据类型/范围"，再校验"参数间整除"，最后校验"依赖前者的派生量（ε 自检）"；顺序固定才能保证同一非法输入得到同一错误文本（2.2.3 §7.2）。

## 12.2 错误处理方式（`[APPROVED]`）

1. **立即返回**清晰文本（含**参数名 + 实际值 + 约束**），**不进入任何窗口计算**；
2. **不修改** `latest_simulation`、不写文件、不打印到 stderr（统一走返回文本）；
3. 返回前缀统一为 **`参数错误：`**（区别于运行期异常的 `检测失败：`）；
4. 校验顺序固定（1→16），保证可重复性；
5. `[APPROVED]` **禁止**静默修正：不得 clamp、不得取整、不得回退默认值、不得忽略多余参数值（例如 `end_mode` 大小写不同也视为非法，应报错而不是自动小写化——除非未来明确批准大小写不敏感）。

## 12.3 `bool` 与数值类型的特殊规则（`[APPROVED]`）

Python 中 `isinstance(True, int) is True`、`True == 1`。因此：

| 参数类别 | 规则 | 实现要点 |
|---|---|---|
| 整数参数（1/3/4/5/6/7/9/10/13） | **必须显式拒绝 bool** | 先判 `isinstance(x, bool)` ⇒ 报错；再判 `isinstance(x, int)` |
| 浮点参数（2） | 拒绝 bool、拒绝 NaN/±Inf、拒绝 `≤ 0` | `isinstance(x, bool)` 先拒绝；`math.isfinite(x)` |
| 字符串参数（11/12） | 拒绝非 str；拒绝大小写变体（除批准） | 严格枚举比较 |
| 布尔参数（14） | **只接受 bool** | 拒绝 `0`/`1`/`"true"` |
| 全部参数 | **拒绝 `None`** | `None` 不是"使用默认值"的合法写法 |

## 12.4 校验与检测的边界

| 项 | 规则 |
|---|---|
| 校验发生在 | 读数据之后、建窗口之前（第 1 层，§3.5） |
| 通道越界与参数越界的先后 | 先 `channel_index` 范围（规则 1），再其余参数 |
| 校验失败时是否读取 `values` | 允许读取 `len(values)` 以判定通道数；**不得**做任何指标计算 |
| 校验失败时 `status` | `error`；文本前缀 `参数错误：` |
| 校验失败时是否输出 `parameters` | **不输出**完整回显（尚未生效）；可输出已解析到的部分（`[UNRESOLVED]`，U19 相关） |

## 12.5 12 个非法参数用例（实现验收必测）

`[APPROVED]` 测试矩阵（每条都必须返回 `error` + `参数错误：` 且**不进入**检测）：

| # | 输入 | 期望命中的规则 |
|---|---|---|
| 1 | `channel_index=-1` | 1 |
| 2 | `channel_index=True` | 1（bool 拒绝） |
| 3 | `switching_frequency_hz=float("nan")` | 2 |
| 4 | `switching_frequency_hz=0` | 2 |
| 5 | `window_cycles=1` | 3 |
| 6 | `window_cycles=7`（不可被 5 整除） | 8 |
| 7 | `step_cycles=0` | 4 |
| 8 | `step_cycles=11`（> `window_cycles`） | 4 |
| 9 | `start_confirm=0` | 5 |
| 10 | `end_confirm=0` | 6 |
| 11 | `trend_lookback_cycles=7`, `step_cycles=2` | 9 |
| 12 | `end_mode="deviation+ppp"` | 11 |
| 13 | `threshold_profile="experimental_B"` | 12 |
| 14 | `min_segment_cycles=-3` | 13 |
| 15 | `verbose=1` | 14 |
| 16 | `long_lookback_cycles=10`, `step_cycles=8` | 10 |

> 表中 16 条并非"12 个"，实现验收应按**全部 16 条**覆盖（2.2.3 §14-2 原文称"12 个非法参数用例"指 12 个用户参数各至少一例；本文件扩展为规则覆盖）。

# 13. 历史实验数值证据（含证据等级）

> 本节所有数值均来自**已记录的历史实验**，本轮**未重跑任何实验**、未运行仿真、未修改数据。每条注明来源与证据等级；`[EXPERIMENTAL]` 一律**不可外推**到其他模型/量级。

## 13.1 实验清单与来源

| 编号 | 实验内容 | 来源文件 / 函数 | 证据等级 |
|---|---|---|---|
| E1 | 索引算术审计（`first_bad` / `confirm_idx` / `t_estimated` / `t_confirmed` / latency） | `m15_2_2_1_5_audit_v4.py` `exp1()`（第 79 行起；关键打印 122/127/133/136–141） | `[EXPERIMENTAL]` |
| E2 | 事件相位扫描（8 相位 × 3 种 `end_confirm`） | 同上 `exp2()` | `[EXPERIMENTAL]` |
| E3 | 短暂扰动位置扫描（5 时长 × 4 位置 × 3 种 `end_confirm` = 60 组；含永久阶跃对照） | 同上 `exp3()`（第 218 行起；`geometric_windows()` L197、`incompatible_indices()` L209） | `[EXPERIMENTAL]` |
| E4 | 窗口数理论式校验 | 同上 `exp4()`（第 308 行起） | `[EXPERIMENTAL]` |
| E5 | 真实数据 191 窗口分位数与三组阈值对比 | `m15_2_2_1_4_steady_v4.py` `exp4()`（第 453 行起；`percentile()` L471、`describe()` L476） | `[EXPERIMENTAL]` |
| E6 | 边界修正无效短段单元测试（5 情形 C1–C5，上游文档称 "v5 E3"） | 纯函数 `finalize()` 位于 `m15_2_2_1_4_steady_v4.py` L164–207；具体实验归属以上游文档命名为准 | `[EXPERIMENTAL]` |
| E7 | 时间差与位置敏感性结论修订 | `m15_2_2_1_6_review.md` §1/§2/§5 | `[EXPERIMENTAL]`（口径修正） |

## 13.2 真实数据统计（E5）

`[EXPERIMENTAL]` 数据：`run_20261104_220410_30dec9`，5587 点，0–10 ms，20 kHz，`window_cycles=10`，`step_cycles=1` ⇒ **191 窗口**。

| 统计项 | 值 | 说明 |
|---|---|---|
| 窗口总数 | **191** | \(=\lfloor(0.01-0.0005)/0.00005\rfloor+1\) |
| 稳态区窗口 | **68** | 人工标注的稳态段内窗口 |
| 过渡区窗口 | **123** | 标注的过渡段内窗口（68+123=191 ✅） |
| 稳态区单步变化（最大） | `d_mean` **0.074%** / `d_rms` **0.069%** / `d_pp` **0.046%** | 远小于 1%/1%/5% |
| 过渡区单步变化 | **3%–33%** | 与稳态区分离明显 |
| `S_pp` 分离度 | **214×** | 稳态 vs 过渡（阈值 5% 处于两者之间） |
| 稳态误拒率（A 组） | **0.00%（0/68）** | `[EXPERIMENTAL]` |
| 过渡区误接受率（A 组） | **6.50%（8/123）** | `[EXPERIMENTAL]` |
| 稳态误拒率（B 组） | 0.00%（0/68） | 与 A 相同 |
| 过渡区误接受率（B 组） | **8.94%（11/123）** | 高于 A（B 组 mean 阈值更宽） |

**解释（不得改写为"B 更优"）**：B 组 `S_mean=1.18% > A 组 1%`，故多接受 3 个紧贴稳态起点的过渡窗口；两组都**不会**把已验证稳态判为非稳态。

## 13.3 结束确认时间差数值（E1 + E7）

`[EXPERIMENTAL]` 数据：事件 5 ms 阶跃、`dT=50 µs`、`W=500 µs`；`first_bad=91`、`last_good=90`。

| \(E_c\) | `first_bad` | `last_good` | `confirm_idx` | `t_estimated` (s) | `t_confirmed` (s) | 实测差 (s) | \(E_c\cdot dT\) | 旧错误式 \((E_c-1)dT+W\) |
|---:|---:|---:|---:|---:|---:|---:|---|---|
| 5 | 91 | 90 | 95 | 0.005000 | 0.005250 | **0.000250** | 0.000250 ✅ | 0.000700 ❌ |
| 10 | 91 | 90 | 100 | 0.005000 | 0.005500 | **0.000500** | 0.000500 ✅ | 0.000950 ❌ |
| 20 | 91 | 90 | 110 | 0.005000 | 0.006000 | **0.001000** | 0.001000 ✅ | 0.001450 ❌ |

结论（`[APPROVED]`，与 §9.3 一致）：

1. 本组**无缺口、`last_good = first_bad − 1`、序列长度恰为 \(E_c\)** ⇒ 4 个条件全部成立 ⇒ 差值 = \(E_c\cdot dT\)；
2. 差值**与 \(W\) 无关**（\(W\) 在相减中抵消）；
3. 旧式 \((E_c-1)dT+W\) 在任何 \(E_c\) 下都**不成立**，已于 M15.2.2.1.6 删除。

## 13.4 事件相位与估计误差（E2）

`[EXPERIMENTAL]` 8 相位 × 3 种 \(E_c\) = **24/24 全部检出**。

| 事件相位 (s) | \(E_c\) | `est_err` = \(t_{est}-t_{event}\) (s) | 实测 \(t_{conf}-t_{event}\) (s) | \(E_c\cdot dT + est\_err\) | 一致 |
|---:|---:|---:|---:|---|---|
| 5.000000 | 5 | +0.000000 | 0.000250 | 0.000250 | ✅ |
| 5.000000 | 20 | +0.000000 | 0.001000 | 0.001000 | ✅ |
| 5.025000 | 5 | −0.000025 | 0.000225 | 0.000225 | ✅ |
| 5.490000 | 5 | −0.000040 | 0.000210 | 0.000210 | ✅ |
| 5.490000 | 20 | −0.000040 | 0.000960 | 0.000960 | ✅ |

- `est_err ∈ [−0.000040, 0] s`，即 \(|est\_err| < dT = 50\ \mu s\)；
- 检出延迟区间：`ec=5` → [0.000210, 0.000250]；`ec=10` → [0.000460, 0.000500]；`ec=20` → [0.000960, 0.001000]；
- **相位影响"估计误差"，不影响"是否检出"**。

## 13.5 窗口数理论式（E4）

`[EXPERIMENTAL]`：几何受影响窗口数

\[
N_{geom} = k_{max} - k_{min} + 1
\]

（窗口区间 \([t_0,t_1]\) 双闭 ∩ 扰动区间 \([s,e)\) 左闭右开）

| 校验 | 结果 |
|---|---|
| 理论式 vs 逐窗口遍历 | **20/20 一致** |
| 旧式 \(\lceil (D+W)/dT \rceil\) | 在 \(D=5\ \mu s\)、相位 6.445 ms 时**差 −1** ⇒ 旧式不可用 |

> 若实现需要"受影响窗口数"统计，必须用 \(N_{geom}\)；该统计**不属于**接口必需输出（U12 诊断量范畴）。

## 13.6 短扰动位置敏感性（E3 + E7）

`[EXPERIMENTAL]` 设计：5 种扰动时长 \(D\) × 4 个位置 × 3 种 `end_confirm`；本节引用 \(E_c=20\) 行。

| 扰动起点相位 (s) | 几何相交窗口数 `geom_n` | **不兼容窗口数 `inc_n`** | `max_run` | 是否触发结束 |
|---:|---:|---:|---:|---|
| 0.005950（窗口起点 / 网格点） | 20 | **19** | 19 | N |
| 0.006200（窗口中点 / 网格点） | 20 | **19** | 19 | N |
| **0.006445（窗口内部 / 非网格点）** | 20 | **20** | 20 | **Y** |
| 0.006450（相邻窗口交界 / 网格点） | 20 | **19** | 19 | N |

其余时长（\(D\) = 5 / 20 / 100 / 300 µs）的 `inc` 约为 10 / 10 / 11 / 15，均远小于 20，故在这些 \(D\) 上位置不影响结论。

**结论（`[APPROVED]`，M15.2.2.1.6 修订第二条）**：

1. 触发条件是 \(inc \ge E_c\)（代码 `if end_run >= params["end_confirm"]`）；
2. 同样 500 µs 扰动，实测 \(inc \in \{19, 20\}\)——**位置敏感性确实存在**，不是"恰好相等"可以否定的现象；
3. 位置敏感性**只在 \(inc\) 接近 \(E_c\)** 时显现；
4. 机理：边界窗口是否判为不兼容，取决于唯一被扰动样本是否落在纹波极值附近 ⇒ 由扰动起点与开关纹波相位的相对关系决定。

**`end_confirm` 对比（E3 汇总）**：

| \(E_c\) | 5–500 µs 短扰动的误结束 | 说明 |
|---:|---|---|
| 5 | **20/20** | 全部误结束 ⇒ 不可用 |
| 10 | **20/20** | 全部误结束 ⇒ 不可用 |
| 20 | **1/20** | 仅 \(D=500\ \mu s\) @ 0.006445 触发 ⇒ 默认值取 20 的依据 |

## 13.7 历史 v4 的 1.45 ms 记录冲突（U16）

`[EXPERIMENTAL]` + `[UNRESOLVED]`：

| 项目 | 内容 |
|---|---|
| 历史记录 | 实验脚本注释中记载 1.45 ms |
| 按当前字段定义的推导 | 无缺口条件下应为 \(E_c\cdot dT\)（例：\(E_c=20\)、\(dT=50\ \mu s\) ⇒ **1.0 ms**） |
| 与旧错误式的关系 | 1.45 ms 恰等于旧错误式 \((E_c-1)\cdot dT + W = 19\times50+500\ \mu s = 1.45\ ms\) — **这正是错误公式的来源** |
| 结论 | 1.45 ms **不得**作为正确性证据；与该冲突相关的历史注释保留、不得静默改写 |

**处理规定**（`[APPROVED]`）：

1. 保留历史记录原样（本轮未修改任何历史文件，见 §19）；
2. 该历史数据在重跑前只能标记为"待核对"；
3. 是否重跑历史实验由人工决定（U16）；
4. **不得**用 1.45 ms 反推任何字段定义。

## 13.8 证据等级与不可外推声明

`[APPROVED]` 必须随文档与工具输出披露：

| # | 限制 | 影响 |
|---|---|---|
| 1 | 全部实验基于 **−3 A、`pp≈3.1 A`、20 kHz、10 ms** 单一模型 | 换模型/量级须重新标定阈值 |
| 2 | `window_cycles=10`、`step_cycles=1`、`subwindow_count=5` 是唯一验证过的组合 | 其他组合的分离度未验证 |
| 3 | `end_confirm=20` 的抗扰结论只在 5 种扰动时长 × 4 位置上验证 | 其他扰动形态未验证 |
| 4 | `min_segment_cycles=10` 仅单元测试级别验证 | 真实数据扫描未做（V1–V4，§8.2.2） |
| 5 | 长趋势阈值无分离实验 | 与短趋势同值属**待验证假设**（U1） |
| 6 | ε=1e−12 s 仅解析推导 | T1–T4 未实跑（U18/V4） |
| 7 | 所有"误接受/误拒率"来自 123/68 个窗口的人工标注 | 标注本身有人为判断成分 |

## 13.9 代码事实索引（供实现逐条核对）

`[CODE FACT]` 本节汇总全文引用的关键代码位置（行号以当前文件 SHA256 为准，见 §1.1）：

| 主题 | 文件 | 位置 |
|---|---|---|
| `PARAMS` 默认阈值 | `m15_2_2_1_3_steady_v3.py` | L29–54 |
| 子窗口指标 `sub_metrics()` | 同上 | L57–79 |
| 窗口生成 `build_windows()` | 同上 | L82–104 |
| 判据评估 `evaluate()` | 同上 | L107–175 |
| 回看 `triple()` / `passed()` | 同上 | L148–169 |
| 结束判据 `incompatible()` | 同上 | L178–206 |
| 检测主循环 `detect()` | 同上 | L208–329 |
| 段收尾（长度 / 有效性） | 同上 | L318–327 |
| 重叠检查 `check_overlaps()` | 同上 | L332 起 |
| `window_metrics()` / `rel()` / `validate_series()` | `m15_2_2_1_2_steady_v2.py` | L90–110 / L85–87 / L67–82 |
| `detect_v4()`（附加结束时刻字段） | `m15_2_2_1_4_steady_v4.py` | L27–161；`detection_confirmed_at` L142 |
| `finalize()`（纯函数 + `invalid_reason`） | 同上 | L164–207 |
| 现有 6 个 Tool 定义 | `server\mcp_server.py` | L597 / L615 / L752 / L988 / L1049 / L1241 |
| `latest_simulation` 载入与来源标记 | 同上 | L271 / L316 / L698–699 / L1070–1071 |
| `analyze_waveform` 默认参数 | 同上 | L752–757 |

# 14. 已知盲区与风险（必须随结果披露）

`[APPROVED]` 以下 12 项必须在文档与工具 `warnings` 中可被使用者获知（2.2.1 §8 + v4 §18 合并）：

| # | 盲区 / 风险 | 实验依据 | 影响 | 缓解 / 备注 |
|---|---|---|---|---|
| 1 | **均值不变、纹波幅度变化**可绕过 `deviation` | v4 U（`pp` 3→8 A）：`deviation` 判 1 段不结束；`deviation+pp` 正确 | 漏报"纹波异常放大" | 默认 `end_mode=deviation+pp` |
| 2 | **极缓慢漂移**可被先接受 | v4 O：40 A/s @ lb=20 先接受（1 ms 内漂移 1.3% < 2%），后被 end 判据拆段；≥100 A/s 直接拒绝 | 起点可能偏早 | 增大 `long_lookback_cycles`（40/80）或收紧 `thr_long_*`（U1） |
| 3 | **10 kHz 振荡与 100 µs 子窗口同周期 ⇒ 结构性盲区** | v3/v4 X、AA-10 kHz：`mean-only` 与 `all3` **均误判为稳态** | 可能漏检 10 kHz 低频振荡 | 需频谱/窄带检测（未验证，D 类第 3 项） |
| 4 | **周期性幅度调制（方波式 pp 变化）**在电平内部无法被起始判据识别 | v3 Z：2 ms 方波 pp，起始判据漏检，仅跳变处由 end 判据捕获 | 段内可能含两个不同纹波电平 | 需"段内基线漂移检查"（未验证） |
| 5 | **`end_confirm` 的位置敏感性** | v4/v5/E3：500 µs 扰动 `inc∈{19,20}`，仅 `inc=20` 的位置触发 | 同幅同宽扰动，位置不同结论不同 | 提高 `end_confirm`（延迟线性增加）或改判据（未验证，U5/U7） |
| 6 | **慢漂移会被拆成多段** | v4 O：40 A/s 出现 2 段，段 1 `end` 6.55 ms 与段 2 起点 6.35 ms 原本重叠 0.2 ms | 段数偏多、边界需钳制 | 边界钳制已修正（§8.1）；是否合并由使用者判断（不做自动合并） |
| 7 | **阈值仅在本模型标定** | 全部实验基于 −3 A、`pp≈3.1 A`、20 kHz、10 ms | 换模型/量级不可直接套用 | 文档与报告必须声明（§13.8） |
| 8 | **事件相位导致估计误差** | E2：`est_err ∈ (−dT, 0]`，最大 −40 µs | 把 `end_time` 当真实事件时刻会偏早 | 同时输出 `end_time` 与 `end_detection_confirmed_at`（§9.3） |
| 9 | **窗口双闭端点使受影响窗口 +1** | E4：\([t_0,t_1]\) 闭 ∩ \([s,e)\) 开 ⇒ 网格相位时窗口数比"直觉"多 1 | 位置敏感性的一部分 | 用 \(N_{geom}=k_{max}-k_{min}+1\)（§13.5） |
| 10 | **无多通道联合判据 / 无自动 `f_sw` 估计** | 未实现 | 多通道需逐通道跑；`f_sw` 需用户给定 | D 类（§3.4） |
| 11 | **缺失窗口语义未定** | U13 未决 | 缺口场景下所有索引/时间结论都可能偏移 | `[IMPLEMENTATION BLOCKED]`（缺口场景） |
| 12 | **阈值口径未统一** | 最小段长有 ε、结束判据无 ε（U4/U18） | 边界附近判定不一致 | 需一致性评审 |

> 上述风险**不得**被简化为"算法已经处理"。任何"已解决"的表述必须附新实验记录。

# 15. 未决事项登记表（U1–U19）

> **本节是实现前的决策登记表。未决项必须由人工决定，任何人（含 Cline）不得代替人工作出算法选择。**
> 编号规则（D4/D5 强制）：编号唯一、语义稳定、引用一致；已被用户决策关闭的事项移入 §15.3，**不得重新登记为未决**。

## 15.1 未决事项总表

| 编号 | 内容 | 当前状态 | 依赖 | 阻塞级别 | 影响章节 |
|---|---|---|---|---|---|
| **U1** | 长趋势阈值**具体数值**（结构已分离，数值未定） | 未决 | 需 `long_*` 独立扫描实验 | 阻塞"长趋势已验证"的表述 | §5.2、§5.3 |
| **U2** | 结束偏离阈值的**基线口径**（现为接受窗口单点值） | 未决 | 需"单点基线 vs 段内滚动中位数"对比 | 非阻塞实现，阻塞精度结论 | §7.1 |
| **U3** | `baseline.pp = 0` 的**下限保护**（现 `scale_pp = 1e-12`） | 未决 | 需构造 `pp=0` 算例 | 非阻塞（纯直流工况风险） | §7.1 |
| **U4** | **结束判据是否引入 ε 容差**（现为严格 `>`，与最小段长 ε 口径不一致） | 未决 | 需一致性评审 | 非阻塞 | §7.1、§14-12 |
| **U5** | 短扰动消抖是否升级（现仅靠 `end_confirm=20`） | 未决 | 需新实验（提高 `ec` / 恢复判据） | 非阻塞（已披露风险） | §13.6、§14-5 |
| **U6** | `verbose` 输出粒度（全部窗口 / 前 N 行 / 仅状态变化行） | 未决 | 需人工选择 | 非阻塞（默认 `False`） | §4.1 |
| **U7** | 位置敏感性是否优化 | 未决 | 需新实验 | 非阻塞 | §14-5 |
| **U8** | `min_segment_cycles` **最终值**（暂定 10） | 未决 | 需 V1–V4（§8.2.2） | 阻塞"参数已冻结"的表述 | §8.2、§4.1 |
| **U9** | B 组阈值是否将来重开 | 未决 | 需新独立验证数据 | 非阻塞（现只接受 `default`） | §5.4 |
| **U10** | `trend_lookback_cycles` 是否**真正解耦**于 `start_confirm` | 未决 | 见下 15.2 | 阻塞短趋势语义的最终形态 | §5.3 |
| **U11** | 长趋势阈值未冻结时**是否允许分批实现** | 未决 | 需人工选择 | 阻塞实施计划 | §18.1 |
| **U12** | 是否对外输出**真实 `R`（run 计数）、`k_cand`** 等起点检测**内部诊断量** | 未决（**与 U14 独立**，D5） | 需人工选择 | 非阻塞（默认不输出） | §10.2 |
| **U13** | **缺失窗口语义**（是否打断 start/end 状态机、缺口后如何重建 `k0`/确认序列、趋势回看空间、缺失基准处理） | 未决 | 6 个子问题见 15.2 | **`[IMPLEMENTATION BLOCKED]`（缺口场景）** | §6.7、§6.8、§6.9 |
| **U14** | 是否对外输出 **j/k 诊断索引映射**（双空间同时披露） | 未决（**与 U12 独立**，D5） | 需人工选择 | 非阻塞 | §10.2 |
| **U15** | **`last_good` 判据与搜索方式** | 未决 | 6 个子问题见 15.2 | **`[IMPLEMENTATION BLOCKED]`（边界定义）** | §7.4、§7.5 |
| **U16** | 历史 v4 的 **1.45 ms** 注释与字段定义冲突 | 未决 | 需人工决定是否重跑 | 非阻塞（已定性为错误公式产物） | §13.7 |
| **U17** | 未确认段与新候选段的**冲突处理细节**（策略已定：截断后者 + warning；5 个细节子项未定） | 部分决策，细节未决 | 5 个子问题见 15.2 | **`[IMPLEMENTATION BLOCKED]`（未确认段场景）** | §8.3 |
| **U18** | **最小段长浮点容差 ε 的最终取值**（候选 1e−12 s） | 未决（**D4 新编号**） | 需 T1–T4 实测（V4） | 阻塞"ε 已冻结"的表述 | §8.2 |
| **U19** | 承载错误文本的**结构化字段名**（`message` / `error` / 不引入） | 未决（**本轮新增**，来自 C2） | 需人工选择 | 非阻塞（最低要求已在 §11.2 给出） | §11.2、§10.1 |

**编号唯一性核对（D4 要求）**：U1–U19 共 19 项，无重复、无缺号；U4 与 U18 为**两个不同问题**（结束判据 ε / 最小段长 ε），不得互相引用为同一问题；U12 与 U14 为两个不同问题（内部诊断量 / 双空间映射）。

## 15.2 未决项的决策子问题（必须一次性全部回答）

### U10：短趋势是否解耦

| 方案 | 内容 | 后果 |
|---|---|---|
| A 保留历史耦合 | \(N_{trend} = start\_confirm\)；若仍暴露 `trend_lookback_cycles`，则必须校验 \(trend\_lookback\_cycles = start\_confirm \times step\_cycles\) | 只表达周期跨度，不能独立改变短趋势 |
| B 真正解耦 | \(N_{trend} = trend\_lookback\_cycles / step\_cycles\) | 需独立实验，不能仅靠数学改写宣称正确 |

`[UNRESOLVED]` 本文件**默认按 B 的结构描述**（因为签名已暴露独立参数），但**不宣称 B 已验证**；若选 A，则 §12.1 规则 9 需增加等式约束。

### U13：缺失窗口语义（6 个子问题，必须同时回答）

1. 缺失窗口是否打断**起始** `run`；
2. 缺失窗口是否打断**结束** `end_run`；
3. 缺口后如何建立新的 `k0`；
4. 缺口后如何建立新的结束确认序列（`first_bad` 取新序列首窗？）；
5. 趋势回看采用 **j 空间还是 k 空间**（D2-C3 已选 j 为**候选**，仍需 U13 最终确认）；
6. 几何回看目标窗口缺失时如何处理（判 `None` / 取更早窗口 / 其他）。

**不能只决定"缺口是否重置 `run`"，而不决定回看与缺失基准的行为。**

### U15：`last_good`

见 §7.5（6 个子问题）。

### U17：未确认段与新候选段冲突

| 子问题 | 状态 |
|---|---|
| 是否接受新段（策略：接受，并截断后者） | **已定（D2-C6）** |
| 前段未确认结束时"前段结束边界"取什么 | 未决 |
| 截断是否影响前段的 `segment_count`/状态 | 未决 |
| 截断与 duration 派生的先后顺序 | 未决 |
| `rejected_segments` 是否记录丢弃前原始边界 | 未决 |
| 截断后仍重叠（内部缺陷）如何处理 | 未决 |

## 15.3 已决策事项（不得重新登记为未决）

### 15.3.1 本轮人工决策 D1–D7

| 决策 | 决定内容 | 落实章节 |
|---|---|---|
| D1 | 未确认结束：`segment_duration_s = data_end − steady_start`；保留 `duration_to_data_end_s`；明确"观测长度"语义 | §9.4 |
| D2-C3 | 趋势回看 j 空间为**候选**，U13 最终决定；登记与 2.2.3 k 空间冲突 | §6.9 |
| D2-C4 | `last_good` 保留 v4 方向（`end_mode_compatible` 向前搜索）为**候选**，U15 决定 | §7.4 |
| D2-C5 | 时间差用通式，`end_confirm·dT` 降为四条件等价式 | §9.3 |
| D2-C6 | 重叠处理保留"截断后者 + warning"，补齐六项强制要求，5 点列待确认 | §8.3 |
| D3 | 新增第 7 个 MCP Tool `detect_steady_state`；本轮不实现 | §3.2、§18.2 |
| D4 | U4 复位为"结束判据 ε"；最小段长 ε 新编 U18 | §15.4 |
| D5 | U12 / U14 分开定义 | §10.2、§15.1 |
| D6 | 冻结依据 = v5 + 2.2.3 联合体；v5 自包含 | 全文 |
| D7 | 冻结前建立只读基线快照；本轮只规定 | §18.3 |

### 15.3.2 早前已决策事项（2.2.3 §12，原样保留）

| 项目 | 决策 |
|---|---|
| 最小段长度 | 10 周期为**暂定候选**，未冻结（U8） |
| 长趋势阈值 | **结构分离**，数值待定（U1） |
| B 组阈值 | 仅作实验配置 `experimental_B`，**不进入正式接口** |
| 结束模式 | 暂保留 `deviation+pp` |
| 短扰动消抖 | 暂不增加机制，保留位置敏感性风险 |
| `verbose` | 默认 `False`，只影响诊断输出，不改变检测结果 |
| 起始时间字段 | 同时保留 `detected_at`（=\(t_0(A)\)）与 `detection_confirmed_at`（=\(t_1(A)\)） |
| MCP 工具数量 | 接受 6 → 7（本轮升级为 D3） |
| 位置敏感性 | 暂不优化 |
| 未确认结束的 duration | `data_end − steady_start` + 独立字段 `duration_to_data_end_s` |

> 注意：`2.2.2 §9-10`（未确认结束口径，"建议 ① 需确认"）已被 **D1** 关闭；`2.2.2 §9-8`（工具数 6→7）已被 **D3** 关闭；`2.2.2 §9-3`（B 组是否保留）已被 **R1 + U9** 处理（不开放，重开需新数据）。

## 15.4 编号变更记录（D4/D5）

| 变更 | 变更前 | 变更后 | 原因 |
|---|---|---|---|
| U4 语义复位 | v4 §15.2/§11.1 用 U4 指"最小段长 ε 取值" | **U4 = 结束判据是否引入 ε 容差**（恢复 2.2.3 §13 原义） | D4：旧 U4 含义必须保留 |
| 新增 U18 | 无 | **U18 = 最小段长浮点容差 ε 的最终取值** | D4：原 U4 的第二层含义重新分配编号 |
| U12/U14 拆分确认 | v4 §16 已在表中分列，但 §15.2 未区分 | 明确：**U12 = 内部诊断量（`R`、`k_cand`）**；**U14 = j/k 双空间映射** | D5：不得合并、不得互相引用 |
| 新增 U19 | 无 | **U19 = 错误文本承载字段名** | 本轮 C2 冲突需要登记 |
| 未改动 | U1–U3、U5–U11、U13、U15–U17 语义与编号保持 | 同左 | D4：编号语义稳定 |

## 15.5 决策依赖图

```
U13（缺失窗口语义）
 ├─ 决定 → 趋势回看空间最终归属（C3；D2-C3 只是候选）
 ├─ 决定 → 起始/结束状态机是否被缺口打断（§6.7）
 ├─ 影响 → U15（last_good 搜索在缺口下如何跳过）
 └─ 影响 → U14（是否必须输出 j/k 映射才能复核）

U15（last_good）
 ├─ 依赖 → U13
 └─ 决定 → end_time 取值 → 影响 §9.3 差值与段长

U17（多段冲突细节）
 ├─ 依赖 → D2-C6（策略已定）
 └─ 决定 → rejected_segments / warnings 细节

U1（长趋势阈值）+ U10（短趋势解耦）
 └─ 共同决定 → §5.2 阈值结构最终形态

U8（min_segment_cycles）+ U18（ε）
 └─ 共同决定 → §8.2 有效性判定最终形态

U4（结束判据 ε）
 └─ 与 U18 口径一致性 → §14-12

U19（错误字段名）
 └─ 决定 → §11.2 返回结构最终形态

U12 / U14（诊断量）
 └─ 决定 → §10.2 诊断字段是否全部对外
```

**结论**：`U13` 是关键路径；在 U13 决策前，缺口场景（数据中存在无法计算的窗口）属于 **`[IMPLEMENTATION BLOCKED]`**，不得实现并宣称正确。

# 16. 实现前检查清单与测试验收

## 16.1 A 类：基础检查（不依赖未决算法选择，`[APPROVED]`）

| # | 检查项 | 通过条件 |
|---|---|---|
| 1 | 12 个用户参数的类型/默认/范围与 §4.1 完全一致 | 逐项比对；`min_segment_cycles` 标注"暂定" |
| 2 | bool 不得冒充整数 | §12.5 第 2、15 条用例通过 |
| 3 | NaN / Inf / 非正数按 §11/§12 处理 | 用例 3、4 通过 |
| 4 | 时间戳重复/倒序不静默跳过 | 构造重复与倒序数据各 1 例，均 `error` + `参数错误：` |
| 5 | 非均匀采样使用真实时间积分 | 与 `window_metrics()` 逐窗口比对差异 = 0 |
| 6 | j 与 k 不混用 | 搜索实现中所有 `_j` / `_k` 命名与换算，代码评审签字 |
| 7 | 所有时间字段由实际窗口时间戳生成 | 不存在"列表下标 × dT"式换算（除已声明名义网格） |
| 8 | `detected_at` 与 `detection_confirmed_at` 语义分离 | 真实数据：0.006400 vs 0.006900（差 \(W\)=0.0005） |
| 9 | `end_time` 与 `end_detection_confirmed_at` 语义分离 | 未确认结束两者均为 `None` |
| 10 | `segment_duration_s` 按 D1 口径 | 未确认结束 = `data_end − steady_start`（真实数据 0.003850） |
| 11 | `duration_to_data_end_s` 不冒充段持续时间 | 文本报告必须标注"观测长度"语义 |
| 12 | 参数错误与检测失败的返回结构一致 | 两者都有 `status` + 规定前缀；不得一路 dict 一路裸字符串 |
| 13 | 长趋势阈值未冻结时不得宣称已验证 | `parameters.frozen.thr_long is False` |
| 14 | 文档不得把代码事实写成未来规范 | 全文按 §1.7 标记；`[CODE FACT]` 段落不得含"必须"式要求 |
| 15 | 不执行 PLECS 仿真、不调用 `plecs.*` | 静态检查：源码中无 `plecs.` 调用 |
| 16 | 不修改正式 server（除获批新增工具外） | 差异审查 + SHA256 对比 |
| 17 | 不修改历史脚本与历史结果 | 差异审查 + SHA256 对比 |
| 18 | 不写任何文件 | 源码中无 `open(..., "w")` / `json.dump` 到磁盘 |
| 19 | 16 条参数校验按固定顺序实现 | §12.5 全部 16 条用例返回预期规则编号 |
| 20 | ε 自检实现且默认参数下通过 | \(1e-12 \le 5\times10^{-11}\) ✅ |

## 16.2 B 类：条件性检查（仅在相关决策批准后生效）

### U13 批准后

- [ ] 缺失窗口对起始 `run` 的影响符合决策；
- [ ] 缺失窗口对结束 `end_run` 的影响符合决策；
- [ ] 缺口后 `k0` 建立规则符合决策；
- [ ] 缺口后 `end_run` 重建规则符合决策；
- [ ] 趋势回看空间（j 或 k）符合决策；
- [ ] 缺失基准窗口的处理符合决策；
- [ ] 缺口前后 `first` / `A` / `confirm` 的索引映射正确（j↔k 一致）。

### U15 批准后

- [ ] `last_good` 符合批准后的兼容性定义；
- [ ] 搜索范围（≥ \(A\)）正确；
- [ ] 是否绑定"最终确认的不兼容序列"符合决策；
- [ ] 5 种 `end_mode` 均按同一套边界定义；
- [ ] 无兼容窗口时的兜底符合决策。

### U17 批准后

- [ ] 未确认段与新段冲突处理符合决策；
- [ ] 是否允许输出重叠区间符合决策；
- [ ] 截断规则、截断后 duration、最小段长复查均一致；
- [ ] `warnings` 与 `rejected_segments` 记录完整。

### U10 / U1 / U8 / U18 / U19 批准后

- [ ] 短趋势解耦方式与参数数量一致（U10）；
- [ ] 长趋势阈值数值与结构一致（U1）；
- [ ] `min_segment_cycles` 最终值 + V1–V4 证据（U8）；
- [ ] ε 最终值与 T1–T4 实测（U18）；
- [ ] 错误文本承载字段名与 schema 一致（U19）。

## 16.3 测试清单（实现阶段必须执行，本轮不执行）

### 16.3.1 单元测试矩阵

| 组 | 用例 | 期望 |
|---|---|---|
| U-A 参数校验 | §12.5 的 16 条 | 全部 `error` + `参数错误：`，且不进入窗口计算 |
| U-B 指标等价 | 常数 / 三角波 / 非均匀 dt 三种手工构造信号 | `mean/rms/pp` 与解析值一致（`rel_tol=1e-9`） |
| U-C 窗口生成 | `bisect` 定位 vs 线性过滤 | 191 窗口样本集合**完全一致** |
| U-D 判据评估 | 与 v4 `evaluate()` 逐字段比对（真实数据 + 20 个合成算例） | 差异 = 0 |
| U-E 状态机 | 与 v4 `detect_v4()` 逐段比对 | `steady_start` / `detected_at` / `end` / 段数差异 = 0 |
| U-F 结束模式 | 5 种 `end_mode` × 6 个静态用例（§7.3.1 A–F） | 与冻结定义一致（缺口相关用例待 U13） |
| U-G 段收尾 | T1–T4（§8.2.1）+ v5 E3 的 C1–C5 | T1–T4 判定完全一致；C2 由无效→有效需签字 |
| U-H 时间公式 | §9.6 两段断言 | 通式成立；条件式仅在 4 条件成立时成立 |
| U-I 结构自检 | §10.7 的 10 条一致性 | 全部通过 |
| U-J 只读性 | 调用前后 `latest_simulation` 深比较 | 完全不变；无文件写入 |

### 16.3.2 端到端验收（真实数据）

| 项 | 期望（§9.5） |
|---|---|
| `status` | `ok` |
| `segment_count` | 1 |
| `steady_start` | 0.006150 |
| `detected_at` | 0.006400 |
| `detection_confirmed_at` | 0.006900 |
| `end_confirmed` | `False` |
| `end_time` / `end_detection_confirmed_at` | `None` / `None` |
| `segment_duration_s` | 0.003850 |
| `duration_to_data_end_s` | 0.003850 |
| `rejected_segments` | `[]`（若实现按 ε 规则，需核对是否存在被剔除短段） |
| `warnings` | 至少含 §10.5 第 3/4/5 条 |

### 16.3.3 回归与差异说明规则

1. 与 v4/v5 实验脚本的逐字段/逐段比对必须**差异 = 0**，**唯一允许**的例外是 C2 的 ε 容差修正（需单独签字）；
2. 若 U13/U15 决策导致差异，必须逐项列出：字段、旧值、新值、原因、对应决策编号；
3. 不得用"结果看起来合理"替代逐字段比对；
4. 任何"改进"必须附新的误拒/误接受统计。

### 16.3.4 验收签字项（实现阶段必须逐项签署）

| # | 签字项 |
|---|---|
| 1 | D1–D7 全部落实（对照 §1.2） |
| 2 | 16 条校验顺序与文本一致 |
| 3 | `min_segment_cycles` 标注"未冻结" |
| 4 | `threshold_profile` 仅接受 `default` |
| 5 | 签名中不存在 `strict_start` |
| 6 | 时间字段 7 项口径一致 |
| 7 | `segment_duration_s` 仅表达 D1 口径 |
| 8 | ε 与 T1–T4 通过；C2 变更已签字 |
| 9 | 盲区提示随结果输出（§10.5） |
| 10 | 未触碰 PLECS / 未写文件 / 未改 `latest_simulation` |
| 11 | 缺口场景若未获 U13 决策，实现必须显式拒绝或明确限定 |

## 16.4 禁止的验收方式

| 禁止 | 原因 |
|---|---|
| 用浮点 `==` 断言时间 | §9.6 |
| 用"段数看起来对"代替逐字段比对 | 掩盖边界误差 |
| 用默认参数下的真实数据单例代表全部场景 | 191 窗口单模型，不可外推 |
| 用 B 组阈值证明"更严格更好" | §5.4 |
| 把历史 1.45 ms 当作期望值 | §13.7 |
| 缺口场景下未获决策即实现并验收 | §15.5 |

# 17. 冲突登记表（doc ↔ doc ↔ code）

> 本表是本文档的**冲突唯一权威清单**。凡本文件与 2.2.1/2.2.2/2.2.3/代码之间的不一致，必须在此登记；**不得静默修改任何一方**。

| 冲突号 | 主题 | A 方 | B 方 | C 方（如适用） | 影响 | 处理与状态 |
|---|---|---|---|---|---|---|
| **C1** | 未确认结束的 `segment_duration_s` | 2.2.2 §9-10：建议到 `data_end` 并标 `duration_to_data_end=True`（⏳ 需确认） | 2.2.3 §10.1/§12：未确认时 `data_end − steady_start` | v3 代码 L322：`data_end` 参与长度；v4 §12.3：未确认时为 `None` | 字段语义、文本报告、验收期望值 | **已关闭（D1）**：采用 `data_end − steady_start` + 独立 `duration_to_data_end_s`；v4 的 `None` 路线作废 |
| **C2** | `status` 4 值与文本错误前缀 | v4 §13.2：4 值 + "具体原因由结构化错误信息或 `message` 表达"（字段未定义） | 2.2.3 §11：规定 `参数错误：`/`检测失败：` 前缀 | `[CODE FACT]` 现有工具全部返回纯文本 | 返回结构一致性 | **部分关闭**：§11.2 给出映射与最低要求；**字段名未定 ⇒ U19** |
| **C3** | 趋势回看空间 | 2.2.3 §4 规则 3：`k` 与 `k − N`（k 空间，`[APPROVED]`） | `[CODE FACT]` v3 L166/L168：`windows[j − N]`（j 空间） | D2-C3：选 j 为**候选** | 阈值语义、缺口场景结论 | **未关闭**：三层并列（§6.9），由 **U13** 决定；若选 k 空间需同步修订 2.2.3（需用户授权） |
| **C4** | `last_good` 定义 | 2.2.3 §3.3：`last_good = max(A, first_bad − 1)` | `[CODE FACT]` v3 L304：同上，且**无兼容性检查** | D2-C4 候选：`end_mode_compatible` 向前搜索 | `end_time`、时间差、段长、`valid` | **未关闭**：候选（§7.4），由 **U15** 决定 |
| **C5** | 结束确认时间差 | 2.2.3 §3.4：`= end_confirm·dT`（"保留"，无前提） | 2.2.1 §4.1：`confirmation_latency_s` "恒等于" | D2-C5 通式：`(confirm_k − last_good_k)·dT` | 时延结论、测试断言 | **已修订（D2-C5）**：通式为主，`E_c·dT` 降为 4 条件等价式；2.2.3 §3.4 需在联合冻结时同步标注 |
| **C6** | 多段重叠表述 | 2.2.3 §11-12：截断后者 + `warnings` | v4 §10.3：**不得**仅写"截断后者"，U17 前属阻塞 | D2-C6：保留截断后者 + warning | 多段输出正确性 | **已定策略 + 细节未决**：§8.3 六项强制 + 5 点待确认（U17） |
| **C7** | MCP 工具数量 | 2.2.3 §9.1/§12：6 → 7 已接受 | v4 §19.3：**不得新增正式 MCP Tool** | D3：新增第 7 个（架构决策） | 服务端架构 | **已决策（D3）**，实现另需授权（§18.2） |
| **C8** | U4 编号语义 | 2.2.3 §13：U4 = 结束判据是否引入 ε | v4 §15.2/§11.1：U4 = 最小段长 ε 取值 | D4 | 未决项引用一致性 | **已修复（D4）**：U4 复位；最小段长 ε ⇒ **U18** |
| **C9** | 窗口网格生成 | 2.2.3 D1：`t0 = data_start + k·dT`（乘法，冻结） | `[CODE FACT]` v3 L90/L102：`start = t[0]`、`start += stride`（累加） | — | 窗口边界微差（≤1e−17 s） | **已定**：实现用乘法；代码差异如实记录（不修改历史脚本） |
| **C10** | `end_confirm` 默认值 | 2.2.3 D2：冻结 20 | `[CODE FACT]` v3 L51：5 | — | 误结束率（20/20 → 1/20） | **已定**：实现必须默认 20；代码现值属实验默认 |
| **C11** | 最小段长单位与容差 | 2.2.3 D3/§8：`min_segment_cycles` + ε | `[CODE FACT]` v3 L53/L327：`min_segment_s=0.0005`、无容差 | — | 边界段有效性（C2 案例） | **已定**：周期单位 + ε；ε 取值 U18 |
| **C12** | 长趋势阈值结构 | 2.2.3 §6.4：`trend_*` 与 `long_*` **结构分离**（`[APPROVED]`） | `[CODE FACT]` v3 L148–169：共用一组（`passed()` 只用 `thr_trend_*`） | — | 长趋势语义 | **结构已定**、**数值未决**（U1） |
| **C13** | 缺失窗口是否打断状态机 | v4 §5.2（候选：打断） | `[CODE FACT]`：不打断（列表遍历无缺口感知） | 2.2.3 未定义 | 缺口场景全部结论 | **未关闭**：U13 |
| **C14** | `verbose` 输出粒度 | 2.2.3 §5.1：默认 `False` 已冻结 | 2.2.1 §9-7：粒度待定 | v4 §15.2：U6 | 诊断输出量 | **默认已定，粒度未决**（U6） |
| **C15** | `min_segment_cycles ≥ window_cycles` 是否强制 | 2.2.1 §9-5：建议强制 | 2.2.3 §5.1：范围只写 `≥ 1` | — | 短段产生概率 | **未关闭**：§8.2 规则 7（并入 U8 决策） |
| **C16** | 设计稿 `strict_start` | 2.2.1 §2.1：曾提议 bool | 2.2.2/2.2.3：已删除（固化为 `all3`） | — | 参数集合 | **已定**：不存在该参数（§4.5） |
| **C17** | 窗口数公式 | 2.2.1 §7.1 / 实测：`floor((T−W)/dT)+1 = 191` | `[CODE FACT]` v3 L92：`while start + width <= t[-1] + 1e-15`（含 `1e-15` 容差） | — | 极端边界下列表长度可能差 1 | **已定**：实现按名义公式生成，容差是否保留 `[UNRESOLVED]`（并入 U18 相关评审） |
| **C18** | 1.45 ms 历史注释 | 历史脚本注释：1.45 ms | 按字段定义推导：1.0 ms（`E_c·dT`） | — | 历史结论可信度 | **未关闭**：U16，且已定性 1.45 ms 来自旧错误式 |

**使用规则**：

1. 任何实现/文档讨论必须引用本表编号，不得口头含糊描述"某个冲突"；
2. 关闭冲突必须在"处理与状态"列写明关闭依据（决策号或实验号）；
3. 新增冲突必须追加编号，**不得复用**已关闭编号。

# 18. 冻结条件、实现授权与版本留痕

## 18.1 冻结条件

### 18.1.1 接口冻结条件（`[APPROVED]` 条件列表）

只有以下 **9 项**全部满足，才能考虑"接口冻结"：

| # | 条件 | 当前状态 |
|---|---|---|
| 1 | 用户参数集合确定（12 项） | ✅ 已满足（§4.1） |
| 2 | 所有参数类型/默认值/范围确定 | ⚠️ 11 项已定；`min_segment_cycles` 取值未定（U8） |
| 3 | 输出字段与返回结构确定（顶层 12 + 段 13 + 诊断 + `rejected_segments`） | ✅ 已满足（§10），除 U12/U14 是否披露诊断量、U19 字段名 |
| 4 | `status` 枚举与语义确定 | ✅ 4 值已定（§11.1）；⚠️ 文本承载字段未定（U19） |
| 5 | 时间字段语义确定（7 项） | ✅ 已满足（§9.1/§9.2/§9.4） |
| 6 | j/k 索引映射确定 | ❌ **未满足**（U13、U14） |
| 7 | 多段结果结构确定 | ⚠️ 结构已定；未确认段冲突细节未定（U17） |
| 8 | 所有未决项均有明确处理结论 | ❌ **未满足**（U1–U19 中 U13/U15/U17 为阻塞级） |
| 9 | 与 2.2.3 的冲突全部关闭或明确降级 | ⚠️ C1/C5/C6/C7/C8 已处理；C3/C4/C13 未关闭 |

**结论**：当前**不满足**接口冻结条件，本文件为**候选稿**。

### 18.1.2 算法冻结条件（接口冻结 ≠ 算法冻结）

算法冻结还须完成（2.2.3/2.2.1 合并，10 项）：

| # | 条件 | 状态 |
|---|---|---|
| 1 | 起始状态机确认 | ✅ 定义已给（§6.5）；⚠️ 缺口场景未定（U13） |
| 2 | 结束状态机确认 | ✅ 定义已给（§7.2）；⚠️ 缺口场景未定（U13） |
| 3 | 缺失窗口处理确认 | ❌ U13 |
| 4 | 趋势回看策略确认 | ❌ U13（D2-C3 仅候选） |
| 5 | `last_good` 算法确认 | ❌ U15 |
| 6 | 多段冲突策略确认 | ⚠️ 策略已定（D2-C6），细节 U17 |
| 7 | 长趋势阈值确认 | ❌ U1 |
| 8 | 最小段长确认 | ❌ U8 + U18 |
| 9 | 边界案例测试（T1–T4、C1–C5、A–F） | ❌ 未执行（本轮禁止实验） |
| 10 | 历史输出对比（逐字段/逐段） | ❌ 未执行 |

## 18.2 实现授权（`[USER DECISION]` D3 不等于授权）

**明确声明**：

1. 本文件是**候选稿**，**不构成代码实现授权**；
2. **D3 是架构决策**（第 7 个 Tool 的位置与职责已定），**不是本轮实现授权**；
3. 在获得用户**显式**实现授权前，禁止：
   - 修改 `server\mcp_server.py`（包括新增 `@mcp.tool()`）；
   - 新增第 7 个 Tool 或修改现有 6 个 Tool 的 schema；
   - 修改 v1–v5 实验脚本、`latest_simulation.json`、`results\runs`、`results\waveforms`；
   - 运行 PLECS 仿真、调用 `plecs.set/save/load/simulate`；
   - 重启 MCP Server；
   - 创建新的文档版本（除用户明确要求）。
4. 授权必须**逐项明确**（授权范围、允许修改的文件、验收标准），不得默认推定。

## 18.3 版本留痕要求（D7：只规定，不执行）

`[USER DECISION]` **D7**：冻结前必须建立**只读基线快照**。本轮**只在本文件规定要求**，**未创建任何快照、未修改其他文件**。

### 18.3.1 快照必须包含的内容

| # | 内容 | 要求 |
|---|---|---|
| 1 | 本文件（v5） | 只读副本 + SHA256 |
| 2 | 2.2.3 参数冻结最终稿 | 只读副本 + SHA256 |
| 3 | 2.2.1 设计稿 / 2.2.2 参数冻结稿 | 只读副本 + SHA256（用于追溯继承关系） |
| 4 | v3 / v4 算法脚本、v2 指标实现、v5 审计脚本 | 只读副本 + SHA256 |
| 5 | `server\mcp_server.py` | 只读副本 + SHA256（冻结时点基线） |
| 6 | `results\latest_simulation.json` | 只读副本 + SHA256（回归基准数据） |
| 7 | 本文件 §1.1 与 §19 的核验表 | 必须与实际快照一致 |

### 18.3.2 快照的纪律

1. 快照目录**只读**（不得作为工作副本继续编辑）；
2. 快照一旦建立，任何后续修改都必须**新建**版本并重新建快照，不得覆盖；
3. 快照必须记录**创建时间**与**建立人**；
4. 快照**不得**包含 `results\runs` / `results\waveforms` 的历史图片（体量大），只需在清单中登记其数量与 SHA256 摘要。

### 18.3.3 本节特别指出的既有风险（v3 已不可恢复）

`[UNRESOLVED]` 里程碑风险：**v3 实体（1,527 行 / 138,799 B / SHA256 `08596B17…018B15`）在磁盘上已不存在**，且：

- 目录中没有 `.bak` / 备份副本；
- `git status` 返回 `fatal: not a git repository`，无版本库可回溯；
- 因此 v3 → v5 的**逐字继承关系不可核验**，本轮只能以 2.2.1/2.2.2/2.2.3 + 代码事实 + D1–D7 重建。

**结论**：D7 的基线快照要求是**必需**的，不是可选项；在快照建立前，任何"冻结"声明都不具备可追溯性。

## 18.4 冻结后变更管理（前置约定）

| 场景 | 要求 |
|---|---|
| 修改冻结定义 | 必须新建版本（v6…），并在修订记录中引用原冲突号/未决号 |
| 关闭未决项 U* | 必须写明决策内容、依据实验、影响的章节与字段 |
| 修改阈值 | 必须附新的误拒/误接受统计（§5.2 禁止事项） |
| 修改返回 schema | 必须同步更新 §10 与文本报告渲染规则，并说明兼容性影响 |
| 修改 2.2.3 | 属于联合冻结依据变更，需用户再次授权（C3/C5 相关） |

# 19. 本轮保护核验（实测）

## 19.1 受保护文件：修改前后指纹对比

`[CODE FACT]` 本轮开始前与结束后各测一次（SHA256 由 PowerShell `Get-FileHash` 计算）：

| 文件 | 字节数 | SHA256（前 = 后） | 结论 |
|---|---|---|---|
| `server\mcp_server.py` | 46,563 | `F58C258776EBED0916CAFEABF75A6C052E69624567C8ACC6B2C2145266FBDF40` | ✅ 未修改 |
| `test\m15_2_2_1_3_steady_v3.py` | 24,616 | `E7883E2FF4BBBD4765849902933A528C0C25080EED941D2BDC5AE25E04881E24` | ✅ 未修改 |
| `test\m15_2_2_1_4_steady_v4.py` | 21,743 | `2850968209E75F1F6EB01ACA572019B60BDF63B2E15E64C7B7A83B9BC180B077` | ✅ 未修改 |
| `test\m15_2_2_2_3_parameter_freeze_final.md` | 34,995 | `51AFF4E6FA57F8799326B2B56DBCDEBA3A5305B8E3DAD4C173C242A05DC9A5AB` | ✅ 未修改 |
| `test\m15_2_2_2_1_interface_design.md` | 36,026 | `CAE2AEBF309D54D6CF16B04D173B96F911F2308CD9EBE3607A07EAD375639754` | ✅ 未修改 |
| `test\m15_2_2_2_2_parameter_freeze.md` | 32,092 | `6449CF6913F58A9CBFBB63A33980E591AD92A7770AEFBD2BA98E20D06E2C8178` | ✅ 未修改 |
| `results\latest_simulation.json` | 234,025 | `B26683E687D2D8D2A4403F762B5B74857C000F01699F0830F11087EA0708F213` | ✅ 未修改 |

## 19.2 进程、工具数与 PLECS 调用

| 核验项 | 实测值 | 结论 |
|---|---|---|
| MCP Server 进程 | PID **25636**，启动时间 **2026-11-05 13:27:33**（本轮开始时与结束时一致） | ✅ 未重启 |
| `@mcp.tool()` 数量 | **6 → 6**（本轮开始前 6，结束后 6） | ✅ 未新增第 7 个 Tool |
| PLECS RPC / 仿真 | **零调用**（未调用 `simulate_model`、未调用 `plecs.set/save/load/simulate`） | ✅ |
| 文件新增/删除/移动/重命名 | **无** | ✅ |
| 本文件之外的写入 | **无**（只改了本文件的正文内容） | ✅ |

## 19.3 本轮唯一被修改的文件

| 项 | 值 |
|---|---|
| 文件 | `test\m15_2_2_2_4_interface_freeze_candidate.md` |
| 修改前 | 1,650 行 / 38,428 B / SHA256 `624DB63EAFA6F42A44F755BE085C3E3621F7804C8D9A4D0D0E3A304F5246570D`（mtime 2026-11-05 16:11:16） |
| 修改后 | 见**交付报告**（行数 / 字节数 / SHA256）——本文件无法在正文中写自身哈希（自引用会改变哈希） |
| 修改性质 | 全文重写为 v5（v4 实体内容被覆盖，其指纹与结构摘要已保留在 §1.1/§1.3 供追溯） |

## 19.4 未做但被要求区分的事

| 项 | 说明 |
|---|---|
| v3 基线比对 | **未做**（v3 实体已不存在，无备份、无 git），风险登记于 §18.3.3 |
| 实验重跑 | **未做**（本轮禁止实验；§13 数值全部引用历史记录） |
| 代码实现 | **未做**（§18.2） |
| 第 7 个 Tool 落地 | **未做**（§18.2） |

# 20. 文档自检与一页速览

## 20.1 自检清单（逐条通过才可交付）

| # | 自检项 | 结果 |
|---|---|---|
| 1 | 不存在把 `[CODE FACT]` 写成 `[APPROVED]` 的表述 | ✅ 每条代码事实均附 `文件:行` 且单独标注 |
| 2 | 不存在把 `[CANDIDATE]` 写成正式实现要求的表述 | ✅ 候选（j 空间回看、`last_good` 向前搜索、分层设计）均标 `[CANDIDATE]` |
| 3 | U13 未决时，所有缺口状态机要求均标为候选 | ✅ §6.7/§6.8/§6.9 |
| 4 | U15 未决时，所有 `last_good` 算法要求均标为候选 | ✅ §7.4/§7.5 |
| 5 | U17 未决时，不声称多段重叠细节已全部确定 | ✅ §8.3.3 列 5 个待确认子项 |
| 6 | U10 未决时，不把 12 个参数写成"已验证的最终解耦形态" | ✅ §15.2 U10 + §5.3 规则 3 |
| 7 | 长趋势阈值未冻结时，不宣称长趋势已经完整验证 | ✅ §5.2 + §13.8 |
| 8 | 所有时间字段定义一致 | ✅ §9.1/§9.2/§9.4 与 §10.2 一致 |
| 9 | 所有 duration 字段定义一致 | ✅ §8.4 与 §9.4 一致（D1 口径） |
| 10 | 所有 j/k 索引定义一致（同一公式不混用空间） | ✅ §2.6 命名约定；§6.6 明确 `R` 不是索引差 |
| 11 | 所有结束时间差公式均注明适用条件 | ✅ §9.3 通式 + 4 条件 |
| 12 | 浮点测试使用合理容差 | ✅ §9.6 + §8.2 |
| 13 | 历史结果与候选结果严格区分 | ✅ §13 全节标 `[EXPERIMENTAL]`；§7.6 构造示例另行标注 |
| 14 | 不把 `min_segment_cycles` 默认值写成已批准 | ✅ §4.1/§8.2.2/§10.4 `frozen:false` |
| 15 | 不把 B 组实验数据写入正式默认值 | ✅ §5.4 |
| 16 | 不删除 2.2.3 的错误前缀机制 | ✅ §11.2/§11.3 |
| 17 | 对 2.2.3 的每处修订均在 §1.4 登记 | ✅ 14 行差异表 |
| 18 | 每处未决项有唯一编号且可追溯 | ✅ §15.1 U1–U19 + §15.4 变更记录 |
| 19 | 文档内部无相互矛盾的编号/字段名 | ✅ 已核（§20.3 引用表） |
| 20 | 文档自洽 ≠ 算法正确；审核通过 ≠ 实现授权 | ✅ 本节末声明 |

**本节全部通过，只能说明文档内部没有发现已知的定义冲突，不能替代人工决策、算法实验或代码验证。**

## 20.2 一页速览（供实现阶段对照）

| 维度 | 内容 | 状态 |
|---|---|---|
| **签名** | `detect_steady_state(12 参数) -> str` | `[APPROVED]`（`min_segment_cycles` 值待冻结） |
| **Tool 位置** | 第 **7** 个 MCP Tool；现有 6 个不变 | `[USER DECISION]` D3 |
| **数据来源** | 仅 `latest_simulation`，只读，不仿真 | `[APPROVED]` |
| **参数** | 12 项（11 冻结 + 1 暂定 10） | `[APPROVED]` / U8 |
| **内部参数** | `subwindow_count=5`、`start_sub_mode=all3`、ε=1e−12（暂定） | 候选 / U18 |
| **阈值** | A 组 `default`：step 1/1/5%、trend 2/2/5%、sub 1/2/5%、dev 20/30/20% | `[APPROVED]`；long 数值 U1 |
| **时间** | \(t_0=data\_start+k\,dT\)、\(t_1=t_0+W\)；7 个字段（起始 4 + 结束 3）+ 2 个 duration | `[APPROVED]` |
| **索引** | `_j` 有效序列 / `_k` 几何；`R` 是计数不是索引差 | `[APPROVED]`；空间归属 U13 |
| **起始判据** | `step_ok ∧ sub_ok(all3) ∧ trend_ok ∧ long_ok`，均须 `is True` | `[APPROVED]` |
| **结束判据** | 5 种 `end_mode`；默认 `deviation+pp`；严格 `>`（无 ε，U4） | `[APPROVED]` |
| **结束触发** | \(end\_run \ge E_c\)，默认 \(E_c=20\) | `[APPROVED]` |
| **时间差** | 通式 \((confirm_k-last\_good_k)dT\)；\(E_c dT\) 仅 4 条件成立时 | `[USER DECISION]` D2-C5 |
| **`last_good`** | 候选：`end_mode_compatible` 向前搜索 | 候选 / U15 |
| **段长** | \(L=\max(\cdot)-steady\_start\)；有效判据 \(L \ge L_{min}-\varepsilon\) | `[APPROVED]`；ε 值 U18 |
| **重叠** | 截断后者 + warning（6 项强制 / 5 点待确认） | D2-C6 / U17 |
| **未确认结束** | `end_time=None`、`end_confirmed=False`、`segment_duration_s=data_end−steady_start` | `[USER DECISION]` D1 |
| **输出** | 顶层 12 必需 + 段 13 必需 + 5 诊断 + `rejected_segments` + `parameters` + `warnings` | `[APPROVED]` |
| **status** | `ok` / `no_data` / `no_segment` / `error`；错误前缀保留 | `[APPROVED]`；字段名 U19 |
| **校验** | 16 条固定顺序，首个失败即返回，`参数错误：` 前缀 | `[APPROVED]` |
| **证据** | 191 窗口；稳态 68 / 过渡 123；A 组误拒 0/68、误接受 6.50%；ec=20 误结束 1/20 | `[EXPERIMENTAL]`，不可外推 |
| **阻塞项** | U13（缺口）、U15（`last_good`）、U17（未确认段细节） | `[IMPLEMENTATION BLOCKED]` |
| **冻结状态** | **候选稿；未冻结；未授权实现** | — |

## 20.3 交叉引用完整性（章节 ↔ 未决项）

| 未决/决策 | 主要出现章节 | 引用一致性 |
|---|---|---|
| D1 | §1.2、§8.4、§9.4、§15.3.1、§17-C1 | ✅ |
| D2-C3 | §1.2、§5.3、§6.9、§15.3.1、§17-C3 | ✅ |
| D2-C4 | §1.2、§7.4、§15.3.1、§17-C4 | ✅ |
| D2-C5 | §1.2、§9.3、§13.3、§15.3.1、§17-C5 | ✅ |
| D2-C6 | §1.2、§8.3、§15.2/§15.3.1、§17-C6 | ✅ |
| D3 | §1.2、§3.2、§15.3.1、§17-C7、§18.2 | ✅ |
| D4 | §1.2、§13.4 表、§15.1、§15.4、§17-C8 | ✅ |
| D5 | §1.2、§10.2、§15.1、§15.4 | ✅ |
| D6 | §1.1、§1.2、§1.4、§15.3.1 | ✅ |
| D7 | §1.2、§15.3.1、§18.3 | ✅ |
| U13 / U15 / U17 | §6.7–§6.9 / §7.4–§7.5 / §8.3 | ✅ |
| U8 / U18 | §4.1、§8.2、§10.4、§15.1 | ✅ |
| U1 | §5.2、§5.3、§13.8、§15.1 | ✅ |
| U12 / U14 | §10.2、§15.1、§15.4 | ✅ |
| U19 | §10.1、§11.2、§15.1、§15.4、§17-C2 | ✅ |

## 20.4 最终原则

> **先冻结定义，再冻结算法；先完成人工审核，再授权实现。**

本文档是**候选稿**：它把接口、参数、判据、时间语义、输出结构与冲突/未决清单写到"可实现"的粒度，但：

1. **不满足冻结条件**（§18.1）；
2. **不构成实现授权**（§18.2）；
3. **不替代人工决策**（U13/U15/U17 等 19 项未决，§15）；
4. **不替代实验验证**（§13 全部为历史证据，`[EXPERIMENTAL]`）。

**下一步**：等待人工审核 → 逐项决策 §15 未决项 → 按 §18.3 建立只读基线快照 → 修订为 v6 或授权实现。
