import xmlrpc.client

proxy = xmlrpc.client.ServerProxy(
    "http://localhost:1080",
    allow_none=True
)

print("正在仿真...")
result = proxy.plecs.simulate("双向DCDC")

time = result["Time"]
current = result["Values"][0]

# ========================================
# M7：电感电流自动分析
# ========================================

# 开关频率
fs = 20000

# 开关周期
Ts = 1 / fs

# 稳态分析窗口：最后 2 ms
steady_window = 0.002

# 全程统计
print("\n========== 全程电流分析 ==========")

print(f"采样点数：{len(current)}")
print(f"仿真时间：{time[0]:.6f} ~ {time[-1]:.6f} s")
print(f"最大电流：{max(current):.4f} A")
print(f"最小电流：{min(current):.4f} A")
print(f"全程峰峰值：{max(current) - min(current):.4f} A")

# 提取最后 2 ms 数据
steady_start = time[-1] - steady_window

steady_data = [
    i for t, i in zip(time, current)
    if t >= steady_start
]

print("\n========== 稳态电流分析 ==========")

print(f"分析区间：{steady_start:.6f} ~ {time[-1]:.6f} s")
print(f"采样点数：{len(steady_data)}")
print(f"平均电流：{sum(steady_data) / len(steady_data):.4f} A")

# 按开关周期计算峰峰值
ripple_list = []

cycle_count = int(steady_window / Ts)

for k in range(cycle_count):

    t_start = steady_start + k * Ts
    t_end = t_start + Ts

    cycle_data = [
        i for t, i in zip(time, current)
        if t_start <= t < t_end
    ]

    if len(cycle_data) >= 2:

        ripple = max(cycle_data) - min(cycle_data)
        ripple_list.append(ripple)

# 输出纹波结果
print("\n========== 开关周期纹波分析 ==========")

print(f"开关频率：{fs} Hz")
print(f"开关周期：{Ts * 1e6:.2f} us")
print(f"有效周期数：{len(ripple_list)}")

if ripple_list:

    print(f"平均纹波：{sum(ripple_list) / len(ripple_list):.4f} A")
    print(f"最大纹波：{max(ripple_list):.4f} A")
    print(f"最小纹波：{min(ripple_list):.4f} A")

else:
    print("有效周期数据不足，无法计算纹波")

# 取最后 2ms 的数据
steady_time = []
steady_current = []

for t, i in zip(time, current):
    if t >= time[-1] - 0.002:
        steady_time.append(t)
        steady_current.append(i)

print("\n========== 稳态电流分析 ==========")
print(f"稳态采样点数：{len(steady_current)}")
print(f"电流最大值：{max(steady_current):.4f} A")
print(f"电流最小值：{min(steady_current):.4f} A")
print(f"电流平均值：{sum(steady_current)/len(steady_current):.4f} A")
print(f"电流峰峰值：{max(steady_current)-min(steady_current):.4f} A")

import matplotlib.pyplot as plt

# ========================================
# M8：自动保存仿真结果
# ========================================

import os
import csv
from datetime import datetime
import matplotlib.pyplot as plt

# 1. 创建本次仿真专属文件夹
base_dir = r"D:\PLECS_AGENT\results"

timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
result_dir = os.path.join(base_dir, f"run_{timestamp}")

os.makedirs(result_dir, exist_ok=True)

# 2. 保存原始波形数据 CSV
csv_path = os.path.join(result_dir, "current_data.csv")

with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
    writer = csv.writer(f)

    writer.writerow(["Time(s)", "Inductor_Current(A)"])

    for t, i in zip(time, current):
        writer.writerow([t, i])

# 3. 保存波形图片 PNG
plt.figure(figsize=(12, 5))

plt.plot(time, current, linewidth=0.8)

plt.xlabel("Time (s)")
plt.ylabel("Inductor Current (A)")
plt.title("PLECS Inductor Current")
plt.grid(True)

plt.tight_layout()

png_path = os.path.join(result_dir, "waveform.png")

plt.savefig(png_path, dpi=200)

# 4. 生成分析报告 TXT
report_path = os.path.join(result_dir, "analysis_report.txt")

with open(report_path, "w", encoding="utf-8") as f:

    f.write("========== PLECS 仿真分析报告 ==========\n\n")

    f.write(f"仿真时间：{datetime.now()}\n")
    f.write(f"模型名称：双向DCDC\n")
    f.write(f"采样点数：{len(current)}\n")
    f.write(f"仿真区间：{time[0]:.6f} ~ {time[-1]:.6f} s\n\n")

    f.write("========== 全程电流分析 ==========\n")
    f.write(f"最大电流：{max(current):.4f} A\n")
    f.write(f"最小电流：{min(current):.4f} A\n")
    f.write(f"全程峰峰值：{max(current) - min(current):.4f} A\n\n")

    f.write("========== 稳态电流分析 ==========\n")
    f.write(f"分析区间：{steady_start:.6f} ~ {time[-1]:.6f} s\n")
    f.write(f"平均电流：{sum(steady_data) / len(steady_data):.4f} A\n")
    f.write(f"最大电流：{max(steady_data):.4f} A\n")
    f.write(f"最小电流：{min(steady_data):.4f} A\n")
    f.write(f"整体峰峰值：{max(steady_data) - min(steady_data):.4f} A\n\n")

    f.write("========== 开关周期纹波分析 ==========\n")
    f.write(f"开关频率：{fs} Hz\n")
    f.write(f"开关周期：{Ts * 1e6:.2f} us\n")
    f.write(f"有效周期数：{len(ripple_list)}\n")

    if ripple_list:
        f.write(
            f"平均纹波：{sum(ripple_list) / len(ripple_list):.4f} A\n"
        )
        f.write(f"最大纹波：{max(ripple_list):.4f} A\n")
        f.write(f"最小纹波：{min(ripple_list):.4f} A\n")
    else:
        f.write("有效周期数据不足，无法计算纹波\n")

# 5. 输出保存位置
print("\n========== M8 文件保存完成 ==========")
print(f"结果文件夹：{result_dir}")
print(f"波形图片：{png_path}")
print(f"原始数据：{csv_path}")
print(f"分析报告：{report_path}")

# 显示波形
plt.show()
