# agent/optimizer —— 固化在代码里的 PI 整定能力

本目录是「脱离对话上下文也能独立运行」的核心：公式、控制知识、目标解析、实验记忆
都在代码/数据里，Agent 只负责编排与决策。

| 文件 | 职责 | 可独立运行 |
|---|---|---|
| `pi_calculator.py` | 纯公式：SI 电路数值 → 两组 PI 初值（含单位、来源、适用条件、检查） | ✅ `python -m agent.optimizer.pi_calculator --L 220e-6 --C 470e-6 --R 30 --vin 21.55 --vout 60` |
| `model_reader.py` | 只读：MCP `get_component` + 真实仿真记录 → `Circuit`（每个参数带来源） | 需 PLECS |
| `knowledge.py` | 电力电子控制知识条目（14 条，按 tag 筛选后注入 Prompt） | ✅ `import agent.optimizer.knowledge as k; print(k.prompt_block(tags=("tuning",)))` |
| `goal_parser.py` | 一句话目标 → 结构化目标（Vref / 超调 / 稳态误差 / 调节时间 / 电流峰值） | ✅ `python -m agent.optimizer.goal_parser "请将母线稳定在60V"` |
| `memory.py` | 实验记忆持久化（JSONL，重启后可读，含每轮 Agent 理由） | ✅ `python -m agent.optimizer.memory --model 双向DCDC_agent_v3_test` |

## 公式（`pi_calculator.py` 顶部有完整推导与适用条件）

```
电流内环：Kp_i = 2*pi*fc_i*L/V_drive   Ki_i = Kp_i*r/L
电压外环：Kp_v = 2*pi*fc_v*C           Ki_v = Kp_v/(R*C)
```

`V_drive` 由工作模式决定（`plant` 参数）：

- `plant="vin"`（默认，任务书形式）：d 直接调制输入电压 → `V_drive = Vin`
- `plant="vout"`：升压 CCM 中 ∂iL/∂d = Vout/L → `V_drive = Vout`

两者不一致时模块会给出警告并算出对照值，**不会静默改公式**。

## 关键边界

- 参数只来自「模型读取」或「用户显式输入」，缺失/为零/量级明显像单位写错时直接报错，
  并提示需要确认哪一项，绝不编造。
- 理论值只是小信号初值（CCM 平均模型、理想元件、内环单位增益），最终参数由真实仿真决定。
- 不硬编码任何历史最优参数；不保存/覆盖 `.plecs` 模型文件。

## 与整定引擎的接口

`agent/tuning/engine.py` 调用顺序：

```
goal_parser.parse_goal → model_reader.read_circuit → pi_calculator.compute_pi
→ 写入并回读 → 分阶段试运行 → 完整仿真 → metrics.analyse/evaluate
→ knowledge.prompt_block + memory.prior_context 注入 LLM 上下文 → 下一组参数
→ … → summary.json/summary.md + memory.remember
```

V4.0 的 `agent/tuning/theory.py` 保留为兼容层（转发到本包），旧测试与旧脚本无需改动。
