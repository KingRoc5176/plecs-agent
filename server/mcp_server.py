
import asyncio
import contextlib
import importlib
import io
import json
import math
import os
import re
import sys
import tempfile
import threading
import time
import uuid
import xmlrpc.client
from datetime import datetime
from pathlib import Path

import matplotlib
from mcp.server.fastmcp import FastMCP, Image
from mcp.types import TextContent

# 绘图后端固定为 Agg（无 GUI 依赖），必须在导入 Figure 之前设置
matplotlib.use("Agg")

from matplotlib.backends.backend_agg import FigureCanvasAgg  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402

import numpy as np  # noqa: E402

# ==================================================
# 1. MCP 服务初始化
# ==================================================

mcp = FastMCP("PLECS Agent")

# RPC 端口：PLECS 的 XML-RPC 设置按大版本号分开存在注册表
# （HKCU\Software\Plexim\PLECS4.7 / PLECS4.8），两台版本实测都监听 1080。
# 需要换端口时设环境变量 PLECS_RPC_PORT，不必改代码。
PLECS_RPC_PORT = int(os.environ.get("PLECS_RPC_PORT", "1080"))

PLECS_RPC_URL = "http://localhost:%d" % PLECS_RPC_PORT

proxy = xmlrpc.client.ServerProxy(
    PLECS_RPC_URL,
    allow_none=True
)

# ==================================================
# 1.1 仿真数据持久化
# ==================================================

# 仓库根目录 = server/ 的上一级，从本文件位置推导（不写死盘符）。
# 代价已经付过一次：PLECS_AGENT 先被塞进 PLECS 安装目录，再跟着搬进 4.7.5
# 安装目录，最后迁到现在的独立目录——每次搬动都会打断写死路径的 MCP 服务（V8.1）。
AGENT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 结果目录：缺省仍是仓库内的 results/（与原行为逐字一致）。
# pip 安装时代码落在 site-packages（不该往那里写数据），或想把产物挪到别处，
# 用 PLECS_AGENT_RESULTS_DIR 覆盖；agent/mcp_launcher.py 在「非仓库目录」下
# 会自动把它设为 ~/.plecs-agent/results，不需要手工填。
RESULTS_DIR = (os.environ.get("PLECS_AGENT_RESULTS_DIR", "").strip()
               or os.path.join(AGENT_ROOT, "results"))

LATEST_SIMULATION_JSON = os.path.join(
    RESULTS_DIR,
    "latest_simulation.json"
)

# 历史归档目录：每次成功仿真独立保存一份，不覆盖已有文件
RUNS_DIR = os.path.join(RESULTS_DIR, "runs")

# run_id 冲突时的重新生成上限
RUN_ID_MAX_ATTEMPTS = 5

# 历史记录 run_id 的 ASCII 白名单（防止路径穿越）
RUN_ID_PATTERN = re.compile(r"[A-Za-z0-9_\-]{1,64}")

# 单个历史 JSON 的大小上限（防止误读超大文件耗尽内存）
MAX_RUN_FILE_BYTES = 200 * 1024 * 1024

# ---- 大数组存储模式（V8.0）----
#
# 背景（2026-11-10 实测，本机 316942 点 × 5 通道）：
#   json.dumps 1.077 s / 31.74 MB，json.loads 0.893 s
#   npz 写盘   0.365 s / 14.51 MB，npz 回读   0.121 s（逐位无损）
# 因此默认把 time / values 放进同名 .npz sidecar，JSON 只留元数据
# （sample_count / time_start_s / channel_count 等分析需要的字段一个不少）。
#
# PLECS_SIM_STORE=json 可整条退回旧行为（全部内联进 JSON），用于回滚。
SIM_STORE_MODE = os.environ.get("PLECS_SIM_STORE", "auto").strip().lower()

if SIM_STORE_MODE not in ("auto", "json"):
    SIM_STORE_MODE = "auto"

# payload 中记录 sidecar 文件名的字段（只存文件名，不存路径，避免被改坏后指向目录外）
ARRAYS_FIELD = "arrays_file"

# 波形图片目录（首次绘图时惰性创建）
WAVEFORMS_DIR = os.path.join(RESULTS_DIR, "waveforms")

# 波形图片默认参数
DEFAULT_PLOT_MAX_POINTS = 10000
PLOT_FIGSIZE = (8, 3)
PLOT_DPI = 100

# 图片文件名冲突时的重新生成上限
WAVEFORM_NAME_MAX_ATTEMPTS = 5

# 中文字体是否已配置（避免重复扫描字体文件）
_cjk_font_ready = False


def _build_payload(
    simulation: dict,
    run_id: str | None = None,
    arrays_file: str | None = None
) -> dict:
    """
    将内存中的 latest_simulation 转换为可持久化的字典。
    保留 analyze_waveform 依赖的 model_name / time / values 三个字段。
    run_id 由调用方生成，latest 与历史归档使用同一个值。

    arrays_file 非空时（V8.0 npz 模式）：不写 time / values，
    只写 ARRAYS_FIELD 指向同名 .npz，以及全部元数据字段
    （sample_count / channel_count / time_start_s / time_end_s / time_span_s）。
    analyze_waveform 仍然可用，因为读回来时会把数组合并进 payload。
    """

    time_data = list(simulation.get("time", []) or [])
    values_data = [
        list(channel) for channel in simulation.get("values", []) or []
    ]

    payload = {
        "run_id": run_id,
        "model_name": simulation.get("model_name"),
        "max_step_s": simulation.get("max_step_s"),
        "stop_time_s": simulation.get("stop_time_s"),
        "channel_count": len(values_data),
        "sample_count": len(time_data),
        # 通道语义（V7.3）：与 values 一一对应，长度不等时不写入，
        # 免得把错位的说明带给下一份历史记录
        "channels": (
            list(simulation.get("channels"))
            if isinstance(simulation.get("channels"), list)
            and len(simulation.get("channels")) == len(values_data)
            else None
        ),
        "model_file": simulation.get("model_file"),
        "time_start_s": time_data[0] if time_data else None,
        "time_end_s": time_data[-1] if time_data else None,
        "time_span_s": (
            time_data[-1] - time_data[0] if time_data else None
        ),
        "saved_at": datetime.now().isoformat(timespec="seconds")
    }

    if arrays_file is None:
        payload["time"] = time_data
        payload["values"] = values_data

    else:
        payload[ARRAYS_FIELD] = arrays_file

    return payload


def _write_payload_pair(
    simulation: dict,
    json_path: str,
    run_id: str | None
) -> tuple[dict, str | None]:
    """
    先写波形数组 sidecar，再产出「只含元数据」的 payload。

    返回 (payload, arrays_error)。任何一步失败都退回「内联 JSON」旧格式，
    因此最坏情况只是慢一点，绝不会丢数据。
    """

    if SIM_STORE_MODE == "json":
        return _build_payload(simulation, run_id), None

    arrays_path = _arrays_path_for(json_path)

    try:
        _write_arrays(
            arrays_path,
            list(simulation.get("time", []) or []),
            [list(channel) for channel in simulation.get("values", []) or []]
        )

    except Exception as exc:                                   # noqa: BLE001
        return (
            _build_payload(simulation, run_id),
            f"{type(exc).__name__}: {exc}"
        )

    return (
        _build_payload(simulation, run_id,
                       arrays_file=os.path.basename(arrays_path)),
        None
    )


def _serialize_payload(payload: dict) -> str:
    """
    将 payload 序列化为 JSON 文本。
    只序列化一次，latest 与历史归档写入同一段文本，
    保证两份文件内容完全一致。
    """

    return json.dumps(payload, ensure_ascii=False)


def _atomic_write_text(text: str, target_path: str) -> str:
    """
    通用原子写：先写同目录临时文件，写入成功后再用 os.replace 替换正式文件，
    避免程序中断产生不完整的正式文件。
    返回正式文件的绝对路径；失败时抛出异常，由调用方处理。
    """

    target_dir = os.path.dirname(target_path) or "."

    os.makedirs(target_dir, exist_ok=True)

    fd, tmp_path = tempfile.mkstemp(
        dir=target_dir,
        prefix="." + os.path.basename(target_path) + "_",
        suffix=".tmp"
    )

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())

        os.replace(tmp_path, target_path)

    except Exception:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise

    return target_path


def _arrays_path_for(json_path: str) -> str:
    """
    与某份 JSON 同名的 .npz sidecar 路径（同目录、同名、换扩展名）。
    """
    stem, _ = os.path.splitext(json_path)

    return stem + ".npz"


def _atomic_write_bytes(data: bytes, target_path: str) -> str:
    """
    二进制版原子写：临时文件写完并 fsync 后才 os.replace 到正式路径。
    """

    target_dir = os.path.dirname(target_path) or "."

    os.makedirs(target_dir, exist_ok=True)

    fd, tmp_path = tempfile.mkstemp(
        dir=target_dir,
        prefix="." + os.path.basename(target_path) + "_",
        suffix=".tmp"
    )

    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())

        os.replace(tmp_path, target_path)

    except Exception:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise

    return target_path


def _write_arrays(target_path: str, time_data: list,
                  values_data: list) -> str:
    """
    把 time / values 写进 npz（float64，逐位无损；不压缩——实测压缩只省 2.2 倍
    体积却更慢，而 14.5 MB 已经很便宜）。

    数组形状：time 一维；values 二维（通道 × 采样点）。
    """

    if not time_data:
        raise ValueError("time 为空，拒绝写波形数组")

    buffer = io.BytesIO()

    np.savez(
        buffer,
        time=np.asarray(time_data, dtype=float),
        values=np.asarray([list(channel) for channel in values_data],
                          dtype=float)
    )

    return _atomic_write_bytes(buffer.getvalue(), target_path)


def _read_arrays(target_path: str) -> tuple[list, list]:
    """
    读 npz → (time 列表, values 列表)。任何异常都向上抛，由调用方决定回退。
    """

    if os.path.islink(target_path):
        raise PermissionError(f"拒绝读取符号链接：{target_path}")

    if not os.path.isfile(target_path):
        raise FileNotFoundError(f"波形数组文件不存在：{target_path}")

    size = os.path.getsize(target_path)

    if size > MAX_RUN_FILE_BYTES:
        raise ValueError(
            f"数组文件过大：{size} 字节，超过上限 {MAX_RUN_FILE_BYTES} 字节"
        )

    with np.load(target_path, allow_pickle=False) as handle:
        time_array = handle["time"]
        value_array = handle["values"]

    if time_array.ndim != 1 or time_array.size == 0:
        raise ValueError("npz 里的 time 不是非空一维数组")

    if value_array.ndim != 2 or value_array.shape[1] != time_array.size:
        raise ValueError(
            f"npz 里的 values 形状 {value_array.shape} "
            f"与 time 长度 {time_array.size} 不匹配"
        )

    if not np.all(np.isfinite(time_array)):
        raise ValueError("npz 里的 time 含非有限值")

    if not np.all(np.isfinite(value_array)):
        raise ValueError("npz 里的 values 含非有限值")

    return (
        time_array.tolist(),
        [row.tolist() for row in value_array]
    )


def _read_payload_with_arrays(json_path: str, payload: dict) -> dict:
    """
    把一份 JSON payload 的波形数组补齐。

    * 旧格式（V7.x 及以前）：time / values 内联在 JSON 里 → 原样返回；
    * 新格式（V8.0）：JSON 里有 arrays_file（缺省为同名 .npz）→ 读 sidecar 合并。

    只接受「纯文件名」，拒绝带目录的写法，避免 payload 被改坏后指向目录外。
    """

    inline = payload.get("time")

    if isinstance(inline, list) and inline:
        return payload

    arrays_name = payload.get(ARRAYS_FIELD)

    if isinstance(arrays_name, str) and arrays_name:
        if os.path.basename(arrays_name) != arrays_name:
            raise ValueError(
                f"{ARRAYS_FIELD} 只允许文件名（不能带目录）：{arrays_name!r}"
            )

        arrays_path = os.path.join(os.path.dirname(json_path), arrays_name)

    else:
        arrays_path = _arrays_path_for(json_path)

    time_data, values_data = _read_arrays(arrays_path)

    merged = dict(payload)
    merged["time"] = time_data
    merged["values"] = values_data

    if merged.get("sample_count") is None:
        merged["sample_count"] = len(time_data)

    if merged.get("channel_count") is None:
        merged["channel_count"] = len(values_data)

    return merged


def _new_run_id() -> str:
    """
    生成运行标识：秒级时间戳 + uuid4 前 6 位。
    即使同一秒内连续仿真，也不会产生重名。
    """

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    return f"run_{stamp}_{uuid.uuid4().hex[:6]}"


def save_latest_simulation(
    simulation: dict,
    run_id: str | None = None,
    mode: str = "full"
) -> str:
    """
    原子化覆盖保存 latest_simulation.json（保持原有兼容行为）。

    mode="none" 时整体跳过（tuning 中间轮次用，避免无谓写盘）；
    mode="full" 才真正落盘。返回正式文件的绝对路径。
    """

    if mode == "none":
        return LATEST_SIMULATION_JSON

    payload, _arrays_error = _write_payload_pair(
        simulation, LATEST_SIMULATION_JSON, run_id
    )
    text = _serialize_payload(payload)

    return _atomic_write_text(text, LATEST_SIMULATION_JSON)


def _reserve_run_id() -> tuple[str, str]:
    """
    生成一个在历史目录中尚未使用的 run_id。
    返回 (run_id, 历史文件路径)；若与已有文件冲突则重新生成并重试。
    """

    os.makedirs(RUNS_DIR, exist_ok=True)

    for _ in range(RUN_ID_MAX_ATTEMPTS):

        run_id = _new_run_id()
        archive_path = os.path.join(RUNS_DIR, run_id + ".json")

        if not os.path.exists(archive_path):
            return run_id, archive_path

    raise RuntimeError(
        f"连续 {RUN_ID_MAX_ATTEMPTS} 次生成的 run_id 均已存在"
    )


def save_simulation_archive(archive_path: str, text: str) -> str:
    """
    原子化保存一份历史归档。
    历史文件不允许覆盖：目标已存在时抛出 FileExistsError，
    由调用方重新生成 run_id。返回历史文件的绝对路径。
    """

    if os.path.exists(archive_path):
        raise FileExistsError(
            f"历史文件已存在，拒绝覆盖：{archive_path}"
        )

    return _atomic_write_text(text, archive_path)


def persist_simulation(simulation: dict, mode: str = "full") -> dict:
    """
    持久化一次仿真结果：先覆盖更新 latest_simulation.json，
    再在历史目录写一份独立归档。

    mode="none"    ：完全跳过写盘（tuning 中间轮次：数据直接留在内存里）；
    mode="summary" ：只写 latest（不写历史归档）；
    mode="full"    ：latest + 历史归档，两份都用同一个 run_id。

    大数组默认写进同名 .npz sidecar，JSON 只留元数据（V8.0）；
    数组写失败会自动退回内联 JSON，不丢数据。
    两份文件分别独立原子写入、分别捕获异常，互不阻塞。
    本函数不向外抛出异常，结果通过返回字典报告。
    """

    outcome = {
        "run_id": None,
        "latest_path": LATEST_SIMULATION_JSON,
        "latest_error": None,
        "latest_arrays_error": None,
        "archive_path": None,
        "archive_error": None,
        "archive_arrays_error": None,
        "mode": mode
    }

    if mode == "none":
        outcome["run_id"] = _new_run_id()
        outcome["latest_path"] = None
        outcome["archive_path"] = None

        return outcome

    # 先确定 run_id 与归档路径，保证两份文件使用同一个标识
    reserve_error = None

    try:
        run_id, archive_path = _reserve_run_id()

    except Exception as exc:
        reserve_error = f"{type(exc).__name__}: {exc}"
        run_id = _new_run_id()
        archive_path = os.path.join(RUNS_DIR, run_id + ".json")

    outcome["run_id"] = run_id
    outcome["archive_path"] = archive_path

    # 1) latest：覆盖更新，保持 M13 的既有行为
    latest_payload, latest_arrays_error = _write_payload_pair(
        simulation, LATEST_SIMULATION_JSON, run_id
    )
    outcome["latest_arrays_error"] = latest_arrays_error

    try:
        outcome["latest_path"] = _atomic_write_text(
            _serialize_payload(latest_payload),
            LATEST_SIMULATION_JSON
        )

    except Exception as exc:
        outcome["latest_error"] = f"{type(exc).__name__}: {exc}"

    # 2) 历史归档：独立捕获，失败不影响 latest
    if reserve_error is not None:
        outcome["archive_error"] = reserve_error

    elif mode == "summary":
        outcome["archive_path"] = None

    else:
        try:
            archive_payload, archive_arrays_error = _write_payload_pair(
                simulation, archive_path, run_id
            )
            outcome["archive_arrays_error"] = archive_arrays_error

            save_simulation_archive(
                archive_path,
                _serialize_payload(archive_payload)
            )

        except Exception as exc:
            outcome["archive_error"] = f"{type(exc).__name__}: {exc}"

    return outcome


def load_latest_simulation() -> dict | None:
    """
    MCP Server 启动时恢复最近一次仿真数据。
    文件不存在或读取失败时返回 None 并打印警告，绝不抛出异常，
    确保不会导致 MCP Server 启动失败。
    """

    print(f"[PLECS Agent] 检查仿真数据文件：{LATEST_SIMULATION_JSON}")

    if not os.path.isfile(LATEST_SIMULATION_JSON):
        print(
            "[PLECS Agent] 警告：未找到历史仿真数据文件，"
            "latest_simulation 为空，请先调用 simulate_model。"
        )
        return None

    try:
        with open(LATEST_SIMULATION_JSON, "r", encoding="utf-8") as handle:
            payload = json.load(handle)

        # V8.0：npz 模式下 time / values 在同名 .npz 里，这里合并回来；
        # 旧格式（内联数组）原样通过
        payload = _read_payload_with_arrays(LATEST_SIMULATION_JSON, payload)

        time_data = payload.get("time")
        values_data = payload.get("values")

        if not isinstance(time_data, list) or not time_data:
            raise ValueError("字段 time 缺失、不是列表或为空")

        if not isinstance(values_data, list) or not values_data:
            raise ValueError("字段 values 缺失、不是列表或为空")

        time_data = [float(value) for value in time_data]
        values_data = [list(channel) for channel in values_data]

        for index, channel in enumerate(values_data):
            if len(channel) != len(time_data):
                raise ValueError(
                    f"通道 {index + 1} 有 {len(channel)} 个点，"
                    f"与时间序列 {len(time_data)} 个点不一致"
                )

        channels_meta = payload.get("channels")

        # 通道语义（V7.3）：长度对不上就丢弃，不让错位的说明混进内存数据
        if not isinstance(channels_meta, list) \
                or len(channels_meta) != len(values_data):
            channels_meta = None

        simulation = {
            "model_name": payload.get("model_name", "unknown"),
            "time": time_data,
            "values": values_data,
            "max_step_s": payload.get("max_step_s"),
            "stop_time_s": payload.get("stop_time_s"),
            "source_run_id": payload.get("run_id"),
            "source_kind": "restore",
            "channels": channels_meta,
            "model_file": payload.get("model_file"),
            "channel_meta_note": None
        }

        print(
            "[PLECS Agent] 已恢复仿真数据："
            f"模型 {simulation['model_name']}，"
            f"采样点数 {len(time_data)}，"
            f"通道数 {len(values_data)}，"
            f"保存时间 {payload.get('saved_at')}"
        )

        return simulation

    except Exception as exc:
        print(
            "[PLECS Agent] 警告：读取仿真数据文件失败："
            f"{type(exc).__name__}: {exc}；"
            "将忽略该文件，latest_simulation 保持为空。"
        )
        return None


def _list_run_files() -> list[str]:
    """
    列出历史目录顶层的 .json 文件名（不递归进子目录）。
    目录不存在或不可读时返回空列表，不抛异常。
    """

    if not os.path.isdir(RUNS_DIR):
        return []

    try:
        names = os.listdir(RUNS_DIR)

    except OSError:
        return []

    return sorted(
        name for name in names
        if name.lower().endswith(".json") and not name.startswith(".")
    )


def _read_run_metadata(path: str) -> dict:
    """
    读取单个历史文件的元数据，读取后立即丢弃 time / values 大数组。
    文件损坏或结构异常时抛出异常，由调用方跳过该文件。
    """

    with open(path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)

    if not isinstance(payload, dict):
        raise ValueError("JSON 顶层不是对象")

    time_data = payload.get("time")
    values_data = payload.get("values")

    sample_count = (
        len(time_data) if isinstance(time_data, list)
        else payload.get("sample_count")
    )

    channel_count = (
        len(values_data) if isinstance(values_data, list)
        else payload.get("channel_count")
    )

    run_id = payload.get("run_id")
    if not run_id:
        run_id = os.path.splitext(os.path.basename(path))[0]

    # 通道语义（V7.3）只是每通道几个短字符串，不占空间，
    # 与 time / values 不同，不需要丢弃；长度不符时同样丢弃。
    channels_meta = payload.get("channels")

    if not isinstance(channels_meta, list) \
            or not isinstance(channel_count, int) \
            or len(channels_meta) != channel_count:
        channels_meta = None

    return {
        "run_id": run_id,
        "model_name": payload.get("model_name", "unknown"),
        "saved_at": payload.get("saved_at"),
        "sample_count": sample_count,
        "channel_count": channel_count,
        "channels": channels_meta,
        "max_step_s": payload.get("max_step_s"),
        "time_start_s": payload.get("time_start_s"),
        "time_end_s": payload.get("time_end_s"),
        "path": path,
        "mtime": os.path.getmtime(path)
    }


def _scan_runs() -> tuple[list[dict], list[str]]:
    """
    扫描历史目录，返回 (按时间倒序的元数据列表, 警告列表)。
    损坏文件跳过并记录警告，不影响其它记录。
    """

    entries = []
    warnings = []

    if not os.path.isdir(RUNS_DIR):
        return entries, warnings

    for name in _list_run_files():

        path = os.path.join(RUNS_DIR, name)

        if not os.path.isfile(path):
            continue

        try:
            entries.append(_read_run_metadata(path))

        except Exception as exc:
            warnings.append(f"{name}：{type(exc).__name__}: {exc}")

    entries.sort(
        key=lambda entry: (
            str(entry.get("saved_at") or ""),
            entry.get("mtime") or 0.0,
            str(entry.get("run_id") or "")
        ),
        reverse=True
    )

    return entries, warnings


def _resolve_run_path(run_id: str) -> str:
    """
    把 run_id 解析为历史文件的绝对路径。
    依次通过 ASCII 白名单、符号链接拒绝、realpath + normcase 范围限制、
    严格文件名匹配与大小上限，防止路径穿越与超大文件。
    """

    if not isinstance(run_id, str) or not RUN_ID_PATTERN.fullmatch(run_id):
        raise ValueError(
            "run_id 不合法（只允许字母、数字、下划线、连字符，长度 1–64）"
        )

    base = os.path.realpath(RUNS_DIR)
    candidate = os.path.join(base, run_id + ".json")

    if os.path.islink(candidate):
        raise PermissionError("拒绝读取符号链接")

    target = os.path.realpath(candidate)

    if os.path.normcase(os.path.dirname(target)) != os.path.normcase(base):
        raise PermissionError("拒绝访问 runs 目录之外的路径")

    if os.path.basename(target) != run_id + ".json":
        raise PermissionError("文件名与 run_id 不匹配")

    if not os.path.isfile(target):
        raise FileNotFoundError(f"历史记录不存在：{run_id}.json")

    size = os.path.getsize(target)

    if size > MAX_RUN_FILE_BYTES:
        raise ValueError(
            f"文件过大：{size} 字节，超过上限 {MAX_RUN_FILE_BYTES} 字节"
        )

    return target


def _to_finite_float(value, label: str) -> float:
    """
    转换为有限浮点数；无法转换或非有限值时抛出异常。
    """

    try:
        number = float(value)

    except (TypeError, ValueError):
        raise ValueError(f"{label} 无法转换为数值：{value!r}")

    if not math.isfinite(number):
        raise ValueError(f"{label} 不是有限数值：{value!r}")

    return number


def _validate_run_payload(payload: dict, run_id: str) -> dict:
    """
    校验历史 JSON 的结构与数值，返回可直接赋给 latest_simulation 的字典。
    任一项不合法即抛出异常，调用方据此保持原内存数据不变。
    """

    if not isinstance(payload, dict):
        raise ValueError("JSON 顶层不是对象")

    file_run_id = payload.get("run_id")

    if file_run_id is not None and file_run_id != run_id:
        raise ValueError(
            f"文件内 run_id（{file_run_id}）与请求的 {run_id} 不一致"
        )

    time_data = payload.get("time")
    values_data = payload.get("values")

    if not isinstance(time_data, list):
        raise ValueError("字段 time 缺失或不是数组")

    if len(time_data) < 2:
        raise ValueError("字段 time 的采样点不足 2 个")

    if not isinstance(values_data, list) or not values_data:
        raise ValueError("字段 values 缺失、不是数组或为空")

    times = [
        _to_finite_float(value, f"time[{index}]")
        for index, value in enumerate(time_data)
    ]

    for index in range(len(times) - 1):
        if not times[index + 1] > times[index]:
            raise ValueError(f"time 未严格递增（索引 {index}）")

    if not times[-1] - times[0] > 0:
        raise ValueError("仿真时间跨度为 0")

    channels = []

    for channel_index, channel in enumerate(values_data):

        if not isinstance(channel, list):
            raise ValueError(f"通道 {channel_index + 1} 不是数组")

        if len(channel) != len(times):
            raise ValueError(
                f"通道 {channel_index + 1} 有 {len(channel)} 个点，"
                f"与 time 的 {len(times)} 个点不一致"
            )

        channels.append([
            _to_finite_float(
                value,
                f"values[{channel_index}][{index}]"
            )
            for index, value in enumerate(channel)
        ])

    channel_count = payload.get("channel_count")

    if channel_count is not None and channel_count != len(channels):
        raise ValueError(
            f"channel_count（{channel_count}）与实际通道数"
            f"（{len(channels)}）不一致"
        )

    sample_count = payload.get("sample_count")

    if sample_count is not None and sample_count != len(times):
        raise ValueError(
            f"sample_count（{sample_count}）与实际点数"
            f"（{len(times)}）不一致"
        )

    max_step_s = payload.get("max_step_s")

    if max_step_s is not None:
        max_step_s = _to_finite_float(max_step_s, "max_step_s")

        if not max_step_s > 0:
            raise ValueError(f"max_step_s 必须大于 0：{max_step_s!r}")

    # stop_time_s 为 V3.3 新增的可选字段，旧记录中没有该字段时保持 None
    stop_time_s = payload.get("stop_time_s")

    if stop_time_s is not None:
        stop_time_s = _to_finite_float(stop_time_s, "stop_time_s")

        if not stop_time_s > 0:
            raise ValueError(f"stop_time_s 必须大于 0：{stop_time_s!r}")

    # 通道语义（V7.3 新增的可选元数据）：结构不符时**丢弃而不是报错**。
    # 它是附加说明，不是波形数据；旧记录没有该字段、或人工改坏了结构，
    # 都不应该让一份完好的波形无法加载。
    channels_meta = payload.get("channels")
    channel_meta_note = None

    if channels_meta is not None:

        if not isinstance(channels_meta, list) \
                or len(channels_meta) != len(channels):
            channel_meta_note = (
                f"文件里的通道语义（{type(channels_meta).__name__}，"
                f"{len(channels_meta) if isinstance(channels_meta, list) else '?'} 项）"
                f"与实际通道数（{len(channels)}）不匹配，已忽略。"
            )
            channels_meta = None

        else:
            channels_meta = [
                item if isinstance(item, dict) else {} for item in channels_meta
            ]

    return {
        "model_name": payload.get("model_name") or "unknown",
        "time": times,
        "values": channels,
        "max_step_s": max_step_s,
        "stop_time_s": stop_time_s,
        "channels": channels_meta,
        "model_file": payload.get("model_file"),
        "channel_meta_note": channel_meta_note
    }


# ==================================================
# 1.2 通道语义（V7.3）
#
# 目的：把「通道 1」变成「通道 1（电流，A）」，让 analyze_waveform /
# plot_waveform 的输出能被直接读懂，而不用回头翻电路图。
#
# 语义全部来自 .plecs 文件里真实存在的事实，不依赖 PLECS 在线状态，
# 也不做任何猜测。证据链（以 双向DCDC.plecs 为例，逐跳可在文件里复核）：
#
#   Values[0]  ← 根级 Terminal{ Type Output;  Index "1" }
#              ← Component{ Type Output; Name "Out1"; Parameter Index="1" }
#              ← Connection{ SrcComponent "Am1"; SrcTerminal 3;
#                            DstComponent "Out1"; DstTerminal 1 }
#              ← Component{ Type Ammeter; Name "Am1" }  → 电流 / A
#
# 任何一跳缺失，就把该通道标成「未识别」，而不是按元件名去猜。
# ==================================================

# 顶层 Output 端口的信号来源类型 → (物理量, 单位)。
# 只收录「上游元件类型本身就决定了物理量」的元件；表里没有的一律未识别。
_OUTPUT_SOURCE_QUANTITY = {
    "Ammeter": ("电流", "A"),
    "Voltmeter": ("电压", "V"),
    "PowerMeter": ("功率", "W"),
    "Wattmeter": ("功率", "W"),
}

# 按模型名定位 .plecs 时要搜索的目录。只读：找不到就如实说找不到。
#
# 队友机器上 PLECS 未必装在 D:\PLECS4.x：设环境变量 PLECS_INSTALL_DIR
# （多个目录用 os.pathsep 分隔，Windows 是分号）后，它的 <安装目录>\projects
# 会排在最前面；下面两条默认候选不动，未设置环境变量时行为不变。
_ENV_PROJECT_ROOTS = tuple(
    os.path.join(part.strip().strip('"'), "projects")
    for part in os.environ.get("PLECS_INSTALL_DIR", "").split(os.pathsep)
    if part.strip().strip('"')
)

MODEL_SEARCH_ROOTS = _ENV_PROJECT_ROOTS + (
    r"D:\PLECS4.7.5\projects",   # 用户工程目录仍在 4.7.5 安装目录下
    r"D:\PLECS4.8.2\projects",   # 4.8.2 下自建 projects 时也能找到（不存在则跳过）
    os.path.join(RESULTS_DIR, "schematics"),
    os.path.join(RESULTS_DIR, "TEST"),
)


def _rpc_model_entries() -> tuple[list[dict], str]:
    """读 RPC `plecs.statistics()` 里的 models 列表（只读，不改任何状态）。

    返回 (entries, error_text)：

    * 成功：entries 是规范化后的
      `[{"id", "filename", "state", "library", "age"}]`，error_text 为空串；
    * 失败（PLECS 未启动 / 该版本不支持 statistics / 返回格式异常）：
      entries 为空列表、error_text 写明原因。

    调用方一律按「拿不到就降级」处理 —— 通道语义与模型定位不能
    因为 RPC 不可用而整体失败。
    """

    try:
        raw = proxy.plecs.statistics()

    except xmlrpc.client.Fault as exc:
        return [], f"plecs.statistics 返回错误：{exc.faultString}"

    except Exception as exc:                                       # noqa: BLE001
        return [], f"无法连接 PLECS（{type(exc).__name__}）：{exc}"

    models = raw.get("models") if isinstance(raw, dict) else None

    if not isinstance(models, list):
        return [], "plecs.statistics 没有返回 models 列表（该 PLECS 版本可能不支持）"

    entries = []

    for item in models:

        if not isinstance(item, dict):
            continue

        model_id = item.get("id")
        filename = item.get("filename")

        if not model_id and not filename:
            continue

        if not model_id:
            model_id = os.path.splitext(os.path.basename(str(filename)))[0]

        entries.append({
            "id": str(model_id),
            "filename": str(filename) if filename else None,
            "state": item.get("state"),
            "library": bool(item.get("library")),
            "age": item.get("age"),
        })

    return entries, ""


def _rpc_model_file(model_name: str) -> str | None:
    """向 PLECS 要模型的真实路径（比扫目录权威）；拿不到返回 None。

    只认 id 精确相等：拿相近名字去凑会在“用户说 A 我却载入 B”时
    静默出错，比找不到更危险。
    """

    entries, _ = _rpc_model_entries()

    for entry in entries:

        if entry["id"] != model_name:
            continue

        filename = entry["filename"]

        if filename and os.path.isfile(filename):
            return os.path.abspath(filename)

    return None


def _resolve_model_file(model_name: str) -> str | None:
    """按模型名定位 .plecs 文件；找不到返回 None。

    两条路，按可靠性递增：

    1. 扫已知目录（`<根>/<模型名>.plecs` + 一层子目录），不做全盘递归；
    2. 目录里找不到时，再问 PLECS 的 `plecs.statistics()`
       —— 它给出的是**已打开模型的真实路径**，能覆盖“模型放在
       projects 之外、但 PLECS 已经载入”的情况。

    第 2 步只在第 1 步失败后执行，因此 PLECS 没开时原有行为完全不变。
    """

    name = (model_name or "").strip()

    if not name or os.sep in name or "/" in name:
        return None

    target = name + ".plecs"

    existing = [root for root in MODEL_SEARCH_ROOTS if os.path.isdir(root)]

    for root in existing:

        direct = os.path.join(root, target)

        if os.path.isfile(direct):
            return direct

    for root in existing:

        try:
            entries = sorted(os.listdir(root))

        except OSError:
            continue

        for entry in entries:

            nested = os.path.join(root, entry, target)

            if os.path.isfile(nested):
                return nested

    # ---- 退回 2：问 PLECS 自己（statistics 给出已打开模型的真实路径） ----
    return _rpc_model_file(name)


def _count_root_output_terminals(document) -> int:
    """数根级 `Terminal { Type Output }` 声明的个数。

    只认缩进为 2 的 Terminal 块：Scope、子系统内部同样有 Terminal 块，
    但缩进更深，必须排除，否则通道数会被放大。
    """

    lines = document.lines
    count = 0
    index = 0

    while index < len(lines):
        line = lines[index]
        indent = len(line) - len(line.lstrip(" "))

        if line.strip() == "Terminal {" and indent == 2:

            depth = 1
            cursor = index + 1
            is_output = False

            while cursor < len(lines) and depth > 0:

                text = lines[cursor].strip()
                depth += text.count("{") - text.count("}")

                if depth > 0 and text.startswith("Type") and "Output" in text:
                    is_output = True

                cursor += 1

            if is_output:
                count += 1

            index = cursor
            continue

        index += 1

    return count


def _output_port_index(block) -> int | None:
    """取 Output 元件的 Index 参数：它决定该元件绑定到第几个输出端口。"""

    raw = block.parameters_dict().get("Index")

    if raw is None:
        return None

    try:
        port = int(str(raw).strip().strip('"'))

    except (TypeError, ValueError):
        return None

    return port if port > 0 else None


def describe_output_channels(model_name: str, model_file=None) -> dict:
    """读出每个顶层输出通道的信号来源、物理量与单位。

    返回 {"ok", "model_file", "channels", "notes"}。channels 按端口号升序，
    每个元素形如:

        {"index": 0, "port": 1, "component": "Out1", "source": "Am1",
         "source_terminal": 3, "source_type": "Ammeter",
         "quantity": "电流", "unit": "A", "label": "电流（Am1）"}

    失败（文件缺失 / 解析异常 / 没有顶层输出）时 ok=False，并在 notes 里
    写明原因，调用方据此降级成「通道 N」，而不是猜一个名字。
    """

    result = {
        "ok": False,
        "model_file": None,
        "channels": [],
        "notes": [],
    }

    path = model_file or _resolve_model_file(model_name)

    if not path:
        result["notes"].append(
            f"未能在已知目录里定位 {model_name}.plecs，通道只能显示编号。"
        )
        return result

    result["model_file"] = path

    try:
        placer = _import_agent_module("agent.plecs.component_placer")
        document = placer.PlecsDocument.load(path)
        connection_map = document.connection_map()

    except Exception as exc:
        result["notes"].append(
            f"解析 {os.path.basename(path)} 失败"
            f"（{type(exc).__name__}: {exc}），通道只能显示编号。"
        )
        return result

    declared_ports = _count_root_output_terminals(document)
    entries = {}

    for block in document.components:

        if block.component_type != "Output":
            continue

        port = _output_port_index(block)

        if port is None:
            result["notes"].append(
                f"Output 元件 {block.name} 没有可用的 Index 参数，已跳过。"
            )
            continue

        if port in entries:
            result["notes"].append(
                f"端口 {port} 上有多个 Output 元件"
                f"（{entries[port]['component']}、{block.name}），"
                f"保留前者；真实通道归属以仿真数据为准。"
            )
            continue

        entries[port] = _channel_entry(document, connection_map, block, port,
                                       result["notes"])

    if not entries:
        result["notes"].append(
            f"{os.path.basename(path)} 里没有任何 Output 元件，"
            f"该模型没有顶层输出端口，仿真不会返回波形。"
        )
        return result

    if declared_ports and declared_ports != len(entries):
        result["notes"].append(
            f"根级 Output 端子声明 {declared_ports} 个，"
            f"但找到 {len(entries)} 个 Output 元件，两者不一致，"
            f"通道归属可能有误，请用仿真数据核对。"
        )

    result["channels"] = [entries[port] for port in sorted(entries)]
    result["ok"] = True

    return result





def describe_channel_text(channels_meta, channel_index: int) -> str:
    """渲染单个通道的语义后缀，例如「电流, A；来源 Am1」。

    语义缺失时明确写「未命名」（压根拿不到 Output 信息）或「未识别」
    （拿到了 Output 元件、但上游不是已知物理量类型），
    绝不用元件名去暗示一个物理量。
    """

    if not isinstance(channels_meta, list) or channel_index >= len(channels_meta):
        return "未命名"

    meta = channels_meta[channel_index]

    if not isinstance(meta, dict):
        return "未命名"

    quantity = meta.get("quantity")
    unit = meta.get("unit")
    source = meta.get("source")

    if quantity and quantity != "未识别":

        text = f"{quantity}, {unit}" if unit else str(quantity)

        if source:
            text += f"；来源 {source}"

        return text

    component = meta.get("component")

    if component:
        source_hint = f"，上游 {source}" if source else ""
        return f"未识别；Output 元件 {component}{source_hint}"

    return "未命名"


def format_channel_heading(channels_meta, channel_index: int) -> str:
    """「通道 1（电流, A；来源 Am1）」——报告与图标题共用同一套写法。"""

    return "通道 %d（%s）" % (
        channel_index + 1,
        describe_channel_text(channels_meta, channel_index)
    )


def resolve_channel_by_name(channels_meta, selector: str,
                            channel_count: int) -> tuple[int | None, str]:
    """按信号名解析通道索引；只有命中**唯一**通道才返回，否则返回错误说明。

    匹配规则（都不区分大小写，忽略首尾空白）：

    * 与通道的 `source`（如 Am1、Vm2）或 `component`（如 Out1）完全相等；
    * 与通道的 `quantity` 完全相等（如「电流」「电压」），且该物理量唯一。

    刻意不做模糊 / 前缀匹配：多通道模型上模糊命中会悄悄分析错通道，
    比直接报错难发现得多。失败时把所有候选通道列出来，让调用方自己选。
    """

    if not isinstance(selector, str) or not selector.strip():
        return None, "参数无效：channel 必须是非空的信号名。"

    if not isinstance(channels_meta, list) or not channels_meta:
        return None, (
            f"当前仿真数据没有通道语义，无法按名查找 {selector!r}。\n"
            "可能原因：模型没有顶层 Output 端口，或 .plecs 定位失败"
            "（详见 simulate_model 输出的「通道」说明）。\n"
            "请改用 channel_index（从 0 开始）。"
        )

    needle = selector.strip().casefold()
    exact: list[int] = []
    by_quantity: list[int] = []

    for position, meta in enumerate(channels_meta):

        if not isinstance(meta, dict) or position >= channel_count:
            continue

        named = [meta.get("source"), meta.get("component")]

        if any(isinstance(value, str) and value.strip().casefold() == needle
               for value in named):
            exact.append(position)
            continue

        quantity = meta.get("quantity")

        if isinstance(quantity, str) and quantity.strip().casefold() == needle:
            by_quantity.append(position)

    def _candidates() -> str:
        rows = [f"  {format_channel_heading(channels_meta, position)}"
                for position in range(min(channel_count, len(channels_meta)))]
        return "\n".join(rows)

    if len(exact) == 1:
        return exact[0], ""

    if len(exact) > 1:
        return None, (
            f"{selector!r} 匹配到 {len(exact)} 个通道，无法确定是哪一个。\n"
            f"请用更具体的元件名（source/component）：\n{_candidates()}"
        )

    if len(by_quantity) == 1:
        return by_quantity[0], ""

    if len(by_quantity) > 1:
        return None, (
            f"{selector!r} 匹配到 {len(by_quantity)} 个「{selector}」通道，"
            f"无法确定是哪一个。\n"
            f"请用具体的元件名（例如 Am1、Vm2）而不是物理量：\n{_candidates()}"
        )

    return None, (
        f"没有通道叫 {selector!r}。\n"
        f"当前 {channel_count} 个通道是：\n{_candidates()}"
    )


def _channel_meta_from_simulation(simulation) -> list:
    """取当前仿真数据的通道语义；没有就返回空列表（显示层再降级）。"""

    if not isinstance(simulation, dict):
        return []

    meta = simulation.get("channels")

    return meta if isinstance(meta, list) else []


def attach_channel_semantics(simulation) -> dict:
    """给刚生成的仿真数据补上通道语义，返回 describe 的结果供报告使用。

    只在缺失时计算一次：整定流程会连续调用多次 analyze_waveform，
    重复解析 .plecs 没有意义。解析失败不会影响仿真结果本身。
    """

    if not isinstance(simulation, dict):
        return {"ok": False, "channels": [], "notes": []}

    existing = simulation.get("channels")

    if isinstance(existing, list) and existing:
        return {
            "ok": True,
            "model_file": simulation.get("model_file"),
            "channels": existing,
            "notes": [],
        }

    described = describe_output_channels(
        simulation.get("model_name") or "",
        simulation.get("model_file")
    )

    channel_count = len(simulation.get("values") or [])

    if described["ok"] and len(described["channels"]) == channel_count:
        simulation["channels"] = described["channels"]
        simulation["model_file"] = described["model_file"]

    elif described["ok"]:
        described["notes"].append(
            f"解析到 {len(described['channels'])} 个输出端口，"
            f"但本次仿真返回 {channel_count} 个通道，两者不一致，"
            f"已放弃通道语义，只显示编号。"
        )
        described["ok"] = False

    simulation["channel_meta_note"] = (
        "；".join(described["notes"]) if described["notes"] else None
    )

    return described


def _channel_entry(document, connection_map, block, port: int,
                   notes: list) -> dict:
    """构造单个通道的语义条目：从 Output 元件往上游追一跳。"""

    entry = {
        "index": port - 1,
        "port": port,
        "component": block.name,
        "source": None,
        "source_terminal": None,
        "source_type": None,
        "quantity": "未识别",
        "unit": None,
        "label": f"未识别（{block.name}）",
    }

    # Output 元件的端子 1 是它的信号输入，上游就挂在这里
    links = connection_map.get(block.name, {}).get(1, [])

    if not links:
        notes.append(
            f"端口 {port}（{block.name}）在上游连线上找不到信号源，"
            f"未标注物理量。"
        )
        return entry

    source_name = links[0].get("to")
    source_block = document.by_name.get(source_name)
    source_type = source_block.component_type if source_block else None

    entry["source"] = source_name
    entry["source_terminal"] = links[0].get("to_terminal")
    entry["source_type"] = source_type

    known = _OUTPUT_SOURCE_QUANTITY.get(source_type or "")

    if known:
        quantity, unit = known
        entry["quantity"] = quantity
        entry["unit"] = unit
        entry["label"] = f"{quantity}（{source_name}）"

    else:
        entry["label"] = f"未识别（{source_name}）"
        notes.append(
            f"端口 {port}（{block.name}）的上游是 "
            f"{source_name}（{source_type or '类型未知'}），"
            f"该类型不在已知物理量映射里，未标注单位。"
        )

    return entry


# 保存最近一次仿真的原始数据
# 启动时若存在持久化文件则自动恢复，读取失败不会影响服务启动
latest_simulation = load_latest_simulation()

# 最近几次仿真的内存副本（V8.0）
# 目的：plecs_tune_pi 在**同一个进程内**连续仿真时，可以直接拿到波形，
# 不必把刚落盘的数据再从磁盘读一遍（实测回读 1 s 仿真要 0.89 s JSON /
# 0.12 s npz）。只保留最近 RECENT_RUNS_LIMIT 条，超出按插入顺序丢弃最老的。
RECENT_RUNS_LIMIT = 4

_RECENT_RUNS: dict = {}


def remember_simulation(run_id: str | None, simulation: dict | None) -> None:
    """把一次仿真的结果登记进内存表（run_id 为空时静默跳过）。"""

    if not run_id or not isinstance(simulation, dict):
        return

    _RECENT_RUNS[run_id] = simulation

    while len(_RECENT_RUNS) > RECENT_RUNS_LIMIT:
        oldest = next(iter(_RECENT_RUNS))
        _RECENT_RUNS.pop(oldest, None)


def get_recent_simulation(run_id: str | None) -> dict | None:
    """按 run_id 取内存中的仿真结果；没有则返回 None（调用方回退读盘）。"""

    if not run_id:
        return None

    return _RECENT_RUNS.get(run_id)


# ==================================================
# 2. 读取元件参数
# ==================================================

@mcp.tool()
def get_component(component_path: str) -> str:
    """
    读取 PLECS 模型中指定元件的参数。
    示例：双向DCDC/R1
    """
    try:
        result = proxy.plecs.get(component_path)
        return str(result)

    except Exception as exc:
        return f"读取失败：{type(exc).__name__}: {exc}"


# ==================================================
# 2.1 写入元件参数（V2 新增，不改变 get_component 行为）
# ==================================================
#
# 以下结论均为对 localhost:1080 实测所得，不依赖推测：
#   - plecs.set(component_path, parameter_name, value) 成功返回 0；
#   - 参数名不存在 → Fault -32500 "Unknown parameter 'xxx'."；
#   - 元件路径不存在 → Fault -32500 "Invalid component path: 'xxx'."；
#   - 值不做语法校验：写入 "not-a-number" 同样返回 0，
#     因此"写入返回 0"不等于"参数已按预期生效"，必须回读核对；
#   - RPC 仅暴露 get/set/load/close/simulate/analyze/scope/codegen/
#     statistics/webserver，没有 save，故本工具不存在"顺手保存"的路径。

# 元件的身份字段：只读，禁止通过本工具修改
SETTABLE_FORBIDDEN_KEYS = ("Name", "Type")

# 单次调用允许修改的参数个数上限
MAX_PARAMETER_WRITES = 20


def _parse_component_parameters(raw) -> dict[str, str]:
    """把 plecs.get 返回的 [[名称, 值], ...] 转换为有序字典。"""

    if not isinstance(raw, (list, tuple)):
        raise ValueError(f"plecs.get 返回类型异常：{type(raw).__name__}")

    parsed: dict[str, str] = {}

    for item in raw:

        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise ValueError(f"plecs.get 返回项格式异常：{item!r}")

        parsed[str(item[0])] = str(item[1])

    return parsed


def _format_parameter_value(name: str, value) -> str:
    """把传入值规范成 PLECS 可接受的字符串表达式。"""

    if isinstance(value, bool):
        raise ValueError(
            f"{name}：不支持布尔值，请传入数值或 \"on\"/\"off\" 文本。"
        )

    if isinstance(value, int):
        return str(value)

    if isinstance(value, float):

        if not math.isfinite(value):
            raise ValueError(f"{name}：{value!r} 不是有限数值。")

        return f"{value:.12g}"

    if isinstance(value, str):

        text = value.strip()

        if not text:
            raise ValueError(f"{name}：取值不能为空字符串。")

        return text

    raise ValueError(f"{name}：不支持的取值类型 {type(value).__name__}。")


def _parameter_values_equal(target: str, actual: str) -> bool:
    """比较目标值与回读值：可解析为数值时按数值比较，否则按文本比较。"""

    try:
        return math.isclose(
            float(target),
            float(actual),
            rel_tol=1e-9,
            abs_tol=1e-12
        )

    except (TypeError, ValueError):
        return target.strip().casefold() == actual.strip().casefold()


@mcp.tool()
def set_component_parameters(
    component_path: str,
    parameters: dict[str, str | float | int | bool]
) -> str:
    """
    修改 PLECS 模型中指定元件的一个或多个参数，并在写入后回读校验。

    示例：set_component_parameters("双向DCDC/R1", {"R": 0.35})

    component_path：元件路径，需与 get_component 使用的路径一致。
    parameters    ：{参数名: 新值}。参数名必须是该元件已存在的参数；
                    新值可以是数值，也可以是 PLECS 表达式文本。

    安全约定：
    - 只写入本次调用显式列出的参数，不触碰其他元件与其他参数；
    - 写入前先完成全部输入校验，任一项不合法则整体不写入；
    - 不保存、不覆盖模型文件（本 RPC 无保存接口，本工具也不调用）；
    - 写入返回 0 不代表值已生效，因此总是回读核对并如实报告。
    """
    # ---------------- 1. 入参校验（全部通过后才写入） ----------------

    if not isinstance(component_path, str) or not component_path.strip():
        return "写入失败：component_path 不能为空，示例：双向DCDC/R1。"

    component_path = component_path.strip()

    if not isinstance(parameters, dict) or not parameters:
        return (
            "写入失败：parameters 必须是非空字典，"
            "示例：{\"R\": 0.35}。"
        )

    if len(parameters) > MAX_PARAMETER_WRITES:
        return (
            f"写入失败：单次最多修改 {MAX_PARAMETER_WRITES} 个参数，"
            f"本次收到 {len(parameters)} 个，未修改任何参数。"
        )

    targets: dict[str, str] = {}
    errors: list[str] = []

    for raw_name, raw_value in parameters.items():

        name = raw_name if isinstance(raw_name, str) else str(raw_name)
        name = name.strip()

        if not name:
            errors.append("参数名为空字符串。")
            continue

        if name in SETTABLE_FORBIDDEN_KEYS:
            errors.append(f"{name}：元件身份字段只读，不允许修改。")
            continue

        try:
            targets[name] = _format_parameter_value(name, raw_value)

        except ValueError as exc:
            errors.append(str(exc))

    if errors:
        return (
            "写入失败：输入校验未通过，未修改任何参数。\n"
            + "\n".join(f"- {line}" for line in errors)
        )


    # ---------------- 2. 读取当前参数（同时确认元件存在） ----------------

    try:
        before = _parse_component_parameters(
            proxy.plecs.get(component_path)
        )

    except Exception as exc:
        return (
            f"写入失败：无法读取元件 {component_path}，未修改任何参数。\n"
            f"{type(exc).__name__}: {exc}"
        )

    missing = [name for name in targets if name not in before]

    if missing:
        return (
            "写入失败：以下参数不存在于该元件，未修改任何参数。\n"
            f"- 缺失参数：{'、'.join(missing)}\n"
            f"- 可用参数：{'、'.join(before.keys())}"
        )

    # ---------------- 3. 逐个写入 ----------------

    records: list[dict] = []

    for name, target in targets.items():

        record = {
            "name": name,
            "before": before[name],
            "target": target,
            "written": None,
            "error": None,
            "after": None,
            "match": None
        }

        try:
            record["written"] = proxy.plecs.set(
                component_path,
                name,
                target
            )

        except Exception as exc:
            record["error"] = f"{type(exc).__name__}: {exc}"

        records.append(record)

    # ---------------- 4. 回读校验 ----------------

    verify_error = None
    after: dict[str, str] = {}

    try:
        after = _parse_component_parameters(
            proxy.plecs.get(component_path)
        )

    except Exception as exc:
        verify_error = f"{type(exc).__name__}: {exc}"

    if verify_error is None:

        for record in records:
            record["after"] = after.get(
                record["name"], "<该参数已不存在>"
            )
            record["match"] = _parameter_values_equal(
                record["target"],
                record["after"]
            )

    # ---------------- 5. 组织返回文本 ----------------

    write_failed = [r for r in records if r["error"] is not None]
    mismatched = [r for r in records if r["match"] is False]

    if verify_error is not None:
        status = "写入后回读校验失败"
    elif write_failed and len(write_failed) == len(records):
        status = "全部写入失败"
    elif write_failed:
        status = "部分参数写入失败"
    elif mismatched:
        status = "写入接口返回成功但回读值不一致"
    else:
        status = "全部成功"

    lines = [
        "参数写入结果",
        "=" * 60,
        f"元件路径：{component_path}",
        f"元件类型：{before.get('Type', '未知')}",
        f"参数个数：{len(records)}",
        f"写入状态：{status}",
    ]

    if verify_error is None:
        lines.append("回读校验：已完成（写入后重新调用 plecs.get）")
    else:
        lines.append(f"回读校验：失败 —— {verify_error}")

    for index, record in enumerate(records, 1):

        lines.append("-" * 60)
        lines.append(f"[参数 {index}] {record['name']}")
        lines.append(f"  修改前：{record['before']}")
        lines.append(f"  目标值：{record['target']}")

        if record["error"] is not None:
            lines.append(f"  写入  ：失败 —— {record['error']}")
        else:
            lines.append(
                f"  写入  ：成功（plecs.set 返回 {record['written']!r}）"
            )

        if verify_error is not None:
            lines.append("  修改后：未获取（回读失败）")
            lines.append("  校验  ：未完成")
            continue

        lines.append(f"  修改后：{record['after']}")

        if record["match"] is True:

            unchanged = _parameter_values_equal(
                record["before"],
                record["after"]
            )

            if unchanged:
                lines.append(
                    "  校验  ：回读值与目标一致，"
                    "但修改前已是该值（本次未产生实际变化）"
                )
            else:
                lines.append("  校验  ：回读值与目标一致，修改已生效")

        else:
            lines.append("  校验  ：回读值与目标不一致，修改未按预期生效")

    lines.append("=" * 60)
    lines.append("其他元件与参数：未改动")
    lines.append("模型文件：未保存、未覆盖（本工具不调用任何保存接口）")

    if write_failed or mismatched or verify_error is not None:
        lines.append("注意：本次存在写入或校验异常，请勿假定参数已生效。")

    return "\n".join(lines)


# ==================================================
# 3. 执行仿真并保存原始波形
# ==================================================

@mcp.tool()
def simulate_model(
    model_name: str,
    max_step_s: float | None = None,
    stop_time_s: float | None = None,
    rel_tol: float | None = None,
    abs_tol: float | None = None,
    persist: str = "full"
) -> str:
    """
    运行指定 PLECS 模型，并在 MCP Server 内保存原始波形。
    示例：双向DCDC

    max_step_s：可选的最大求解步长（单位：秒）。
                为 None 时按模型自身的仿真参数运行；
                给出数值时通过 XML-RPC 的 SolverOpts -> MaxStep 覆盖，
                用于获取更密集的输出采样数据。

    stop_time_s：可选的仿真时长（单位：秒），从模型起始时间起算。
                为 None 时按模型自身 Simulation Parameters 中的 TimeSpan 运行；
                给出数值时通过 XML-RPC 的 SolverOpts -> TimeSpan 覆盖，
                仅对本次仿真有效，不修改模型参数、不写模型文件。

    rel_tol / abs_tol（V8.0）：可选的求解器相对/绝对误差容限，
                通过 SolverOpts -> RelTol / AbsTol 下发；None 表示不动。
                实测提醒（2026-11-10，单相全桥整流_layout）：
                    本模型默认 RelTol 就是 1e-3（显式设 1e-3 与不设逐位相同），
                    放宽到 1e-2 只快 17% 却改变波形；MaxStep / InitialStepSize
                    不构成约束；Refine 只能加密不能抽稀。
                所以**缩短 stop_time_s 才是可靠的提速手段**。

    persist（V8.0）：落盘模式。
                    "full"    ：latest + runs 历史归档（默认，与旧行为一致）；
                    "summary" ：只写 latest，不写历史归档；
                    "none"    ：完全不落盘，波形只留在内存 latest_simulation 里。
                无论哪种模式，analyze_waveform 都照常可用。
                默认把 time / values 写进同名 .npz，JSON 只留元数据
                （实测 1 s 仿真：31.74 MB / 1.08 s → 14.51 MB / 0.37 s）。

    注意：max_step_s 与 stop_time_s 语义独立。
    MaxStep 只限制单步的最大步长，不能决定仿真何时结束；
    仿真结束时间由 TimeSpan 决定。
    官方帮助（Simulation Scripts -> Solver Options in Scripted Simulations）注明
    SolverOpts.StopTime 已废弃，新代码应使用 SolverOpts.TimeSpan。
    """
    global latest_simulation

    # ------------------------------
    # max_step_s 合法性检查
    # ------------------------------

    if max_step_s is not None:

        try:
            max_step_s = float(max_step_s)

        except (TypeError, ValueError):
            return (
                f"max_step_s 参数无效：{max_step_s!r}，"
                "要求为大于 0 的数值（单位：秒）。"
            )

        if not (max_step_s > 0) or max_step_s == float("inf"):
            return (
                f"max_step_s 参数无效：{max_step_s!r}，"
                "要求为大于 0 的有限数值（单位：秒）。"
            )

    # ------------------------------
    # stop_time_s 合法性检查
    # ------------------------------

    if stop_time_s is not None:

        try:
            stop_time_s = float(stop_time_s)

        except (TypeError, ValueError):
            return (
                f"stop_time_s 参数无效：{stop_time_s!r}，"
                "要求为大于 0 的数值（单位：秒）。"
            )

        if not (stop_time_s > 0) or stop_time_s == float("inf"):
            return (
                f"stop_time_s 参数无效：{stop_time_s!r}，"
                "要求为大于 0 的有限数值（单位：秒）。"
            )

    # ------------------------------
    # rel_tol / abs_tol 合法性检查（V8.0）
    # ------------------------------

    for label, value in (("rel_tol", rel_tol), ("abs_tol", abs_tol)):

        if value is None:
            continue

        try:
            number = float(value)

        except (TypeError, ValueError):
            return (
                f"{label} 参数无效：{value!r}，"
                "要求为大于 0 的有限数值（None 表示不改动）。"
            )

        if not (number > 0) or not math.isfinite(number):
            return (
                f"{label} 参数无效：{value!r}，"
                "要求为大于 0 的有限数值（None 表示不改动）。"
            )

        if label == "rel_tol":
            rel_tol = number
        else:
            abs_tol = number

    # ------------------------------
    # persist 落盘模式合法性检查（V8.0）
    # ------------------------------

    persist = str(persist or "full").strip().lower()

    if persist not in ("full", "summary", "none"):
        return (
            f"persist 参数无效：{persist!r}，"
            "只允许 full / summary / none（默认 full）。"
        )

    try:
        # 只把显式给出的量放入 SolverOpts，
        # 未指定时保持旧的调用方式（完全按模型自身参数运行）
        solver_opts = {}

        if max_step_s is not None:
            solver_opts["MaxStep"] = max_step_s

        if stop_time_s is not None:
            solver_opts["TimeSpan"] = stop_time_s

        if rel_tol is not None:
            solver_opts["RelTol"] = rel_tol

        if abs_tol is not None:
            solver_opts["AbsTol"] = abs_tol

        if solver_opts:
            result = proxy.plecs.simulate(
                model_name,
                {"SolverOpts": solver_opts}
            )
        else:
            result = proxy.plecs.simulate(model_name)

        if max_step_s is None:
            max_step_desc = "未指定（使用模型自身的仿真参数）"
        else:
            max_step_desc = (
                f"{max_step_s:.3e} s"
                "（本次通过 SolverOpts.MaxStep 覆盖）"
            )

        if stop_time_s is None:
            stop_time_desc = "未指定（使用模型自身的 TimeSpan）"
        else:
            stop_time_desc = (
                f"{stop_time_s:.6f} s"
                "（本次通过 SolverOpts.TimeSpan 覆盖）"
            )

        time_data = list(result.get("Time", []))
        values_data = [
            list(channel) for channel in result.get("Values", [])
        ]

        if not time_data:
            latest_simulation = None
            return (
                f"模型 {model_name} 已执行仿真，"
                "但没有获取到波形数据。"
                "请检查模型是否配置了顶层 Outport。"
            )

        if any(len(channel) != len(time_data)
               for channel in values_data):
            latest_simulation = None
            return "仿真数据异常：时间序列与输出通道长度不一致。"

        # 校验实际时间跨度是否与请求的仿真时长一致
        stop_time_note = ""

        if stop_time_s is not None:
            actual_span = time_data[-1] - time_data[0]
            tolerance = max(1e-9, stop_time_s * 1e-6)

            if abs(actual_span - stop_time_s) > tolerance:
                stop_time_note = (
                    f"\n注意：请求仿真时长 {stop_time_s:.6f} s，"
                    f"实际时间跨度 {actual_span:.6f} s，两者不一致。"
                )

        latest_simulation = {
            "model_name": model_name,
            "time": time_data,
            "values": values_data,
            "max_step_s": max_step_s,
            "stop_time_s": stop_time_s
        }

        # 通道语义（V7.3）：从 .plecs 顶层 Output 元件往上游追一跳，
        # 把「通道 1」认成「电流 / A」。解析失败只影响显示，不影响数据本身。
        channel_semantics = attach_channel_semantics(latest_simulation)

        # 持久化本次仿真数据：latest 覆盖更新 + 历史独立归档
        # 两份文件分别独立捕获异常，均不影响分析流程与返回结果
        persist_result = persist_simulation(latest_simulation, mode=persist)

        # 记录内存数据的来源标识（不写入磁盘 payload）
        latest_simulation["source_run_id"] = persist_result["run_id"]
        latest_simulation["source_kind"] = "simulate"

        # V8.0：登记进内存表，plecs_tune_pi 连续仿真时可直接取用，不必回读磁盘
        remember_simulation(persist_result["run_id"], latest_simulation)

        if persist == "none":
            save_desc = (
                "未落盘（persist=none，波形只保留在内存），"
                f"run_id={persist_result['run_id']}"
            )

        elif persist_result["latest_error"]:
            save_desc = f"保存失败：{persist_result['latest_error']}"

        else:
            save_desc = f"已保存至 {persist_result['latest_path']}"

        arrays_note = ""

        if persist_result.get("latest_arrays_error"):
            arrays_note = (
                "\n波形数组 sidecar 写入失败，已退回内联 JSON："
                f"{persist_result['latest_arrays_error']}"
            )

        if persist == "none" or persist_result["archive_path"] is None:
            archive_desc = "未写历史归档"

        elif persist_result["archive_error"]:
            archive_desc = (
                f"保存失败：{persist_result['archive_error']}"
            )

        else:
            archive_desc = (
                f"{persist_result['run_id']} → "
                f"{persist_result['archive_path']}"
            )

        sample_count = len(time_data)
        channel_count = len(values_data)

        channel_info = []
        channel_meta = latest_simulation.get("channels")

        for i, channel in enumerate(values_data):
            if channel:
                channel_info.append(
                    f"{format_channel_heading(channel_meta, i)}："
                    f"最小值={min(channel):.6f}，"
                    f"最大值={max(channel):.6f}"
                )

        channel_note = ""

        if channel_semantics.get("notes"):
            channel_note = (
                "\n通道语义说明："
                + "；".join(channel_semantics["notes"])
            )

        return (
            f"模型：{model_name}\n"
            f"仿真状态：完成\n"
            f"MaxStep：{max_step_desc}\n"
            f"仿真时长：{stop_time_desc}\n"
            f"仿真起始时间：{time_data[0]:.6f} s\n"
            f"仿真结束时间：{time_data[-1]:.6f} s\n"
            f"采样点数：{sample_count}\n"
            f"输出通道数：{channel_count}\n"
            + "\n".join(channel_info)
            + stop_time_note
            + channel_note
            + f"\n数据文件：{save_desc}"
            + f"\n历史文件：{archive_desc}"
            + arrays_note
            + "\n原始波形已保存在 MCP Server 内存中。"
        )

    except Exception as exc:
        latest_simulation = None
        return f"仿真失败：{type(exc).__name__}: {exc}"


# ==================================================
# 4. 波形自动分析
# ==================================================

# ==================================================
# 3.0 效率分析辅助（V7.5：补齐「图④ 效率」这一项）
# ==================================================
#
# 效率不靠猜通道：efficiency 参数必须显式点名「哪个通道是 Vin / Iin / Vout / Iout」
# （或直接给两个功率通道）。没点名时只在报告末尾列候选，绝不替调用方挑一对通道——
# 挑错了会算出一个「看着合理、其实算的是别处功率」的数值，比不给更危险。

EFFICIENCY_LABELS = {
    "vin": "输入电压",
    "iin": "输入电流",
    "vout": "输出电压",
    "iout": "输出电流",
    "pin": "输入功率",
    "pout": "输出功率",
}

# 通道单位与角色应有的单位（只用于提示，不阻止计算）
EFFICIENCY_EXPECTED_UNIT = {"vin": "V", "iin": "A", "vout": "V", "iout": "A",
                            "pin": "W", "pout": "W"}

EFFICIENCY_ROLE_ORDER = ("vin", "iin", "vout", "iout", "pin", "pout")
EFFICIENCY_FOUR = ("vin", "iin", "vout", "iout")
EFFICIENCY_TWO = ("pin", "pout")


def _split_efficiency_spec(spec: str) -> list:
    """按逗号/分号切开 efficiency 字符串（两种写法共用同一个切分）。"""

    text = spec.strip()

    for separator in (";", ","):
        if separator in text:
            return [item.strip() for item in text.split(separator)]

    return [text]


def _resolve_efficiency_channel(text: str, channels_meta, channel_count: int):
    """把 "2" / "0" / "Vm1" 解析成通道索引 → (索引|None, 问题说明)。"""

    token = str(text or "").strip()

    if not token:
        return None, "efficiency 里有空通道"

    # 纯整数按 channel_index 理解（从 0 开始）
    stripped = token[1:] if token.startswith(("+", "-")) else token

    if stripped.isdigit():
        index = int(token)

        if index < 0 or index >= channel_count:
            return None, (f"efficiency 里的通道索引 {index} 超出范围"
                          f"（当前 {channel_count} 个通道，有效 0～{channel_count - 1}）")

        return index, ""

    index, problem = resolve_channel_by_name(channels_meta, token, channel_count)

    if index is None:
        return None, f"efficiency 里的通道 {token!r} 无法确定：\n{problem}"

    return index, ""


def _parse_efficiency_spec(spec, channels_meta, channel_count: int):
    """解析 efficiency 参数 → ({角色: 通道索引}, 问题说明)。

    支持两种写法：

    * 位置式 `"2,3,0,1"`：依次是 vin, iin, vout, iout（每段可以是索引或通道名）
    * 角色式 `"vin=Vm1,iin=Am1,vout=Vm2,iout=Am2"`：
      角色为 vin/iin/vout/iout（V×I 四段）或 pin/pout（功率两段）
    """

    if not isinstance(spec, str) or not spec.strip():
        return None, "参数无效：efficiency 必须是非空字符串"

    pieces = [item for item in _split_efficiency_spec(spec) if item]
    roles: dict = {}

    if any("=" in piece for piece in pieces):

        if len(pieces) not in (2, 4):
            return None, (f"efficiency 给了 {len(pieces)} 段：{spec!r}；"
                          "角色式应写 4 段（vin,iin,vout,iout）或 2 段（pin,pout）")

        for piece in pieces:
            if "=" not in piece:
                return None, (f"efficiency 混用了两种写法：{piece!r} 缺 `=`；"
                              "要么全部写 角色=通道，要么全部写通道索引")

            left, right = piece.split("=", 1)
            role = left.strip().lower()

            if role not in EFFICIENCY_LABELS:
                return None, (f"efficiency 里的角色 {left.strip()!r} 不认识；"
                              f"可用：{'、'.join(EFFICIENCY_ROLE_ORDER)}")

            if role in roles:
                return None, f"efficiency 里的角色 {role} 重复"

            index, problem = _resolve_efficiency_channel(right, channels_meta,
                                                         channel_count)

            if index is None:
                return None, problem

            roles[role] = index

    else:

        if len(pieces) != 4:
            return None, (f"efficiency 给了 {len(pieces)} 段：{spec!r}；"
                          "位置式必须是 4 段（vin,iin,vout,iout），"
                          "例如 \"2,3,0,1\" 或 \"Vin,Iin,Vout,Iout\"")

        for role, piece in zip(EFFICIENCY_FOUR, pieces):
            index, problem = _resolve_efficiency_channel(piece, channels_meta,
                                                         channel_count)

            if index is None:
                return None, problem

            roles[role] = index

    if all(role in roles for role in EFFICIENCY_FOUR):
        return {role: roles[role] for role in EFFICIENCY_FOUR}, ""

    if all(role in roles for role in EFFICIENCY_TWO):
        return {role: roles[role] for role in EFFICIENCY_TWO}, ""

    return None, (
        "efficiency 需要凑齐 vin/iin/vout/iout 四个通道（用电压×电流算功率），"
        "或者 pin/pout 两个功率通道（直接给功率）；当前只有 %s"
        % "、".join(role for role in EFFICIENCY_ROLE_ORDER if role in roles))


def _window_mean_weighted(time_data: list, values: list,
                          start_time: float):
    """稳态窗口内的时间加权平均值（梯形积分）；点不足时返回 None。"""

    integral = 0.0
    duration = 0.0
    previous = None

    for t, v in zip(time_data, values):

        if t < start_time:
            continue

        if previous is not None:
            dt = t - previous[0]

            if dt > 0:
                integral += (previous[1] + v) / 2.0 * dt
                duration += dt

        previous = (t, v)

    if duration <= 0:
        return None

    return integral / duration


def _efficiency_units(channels_meta, channel_index: int):
    """取某通道的 (quantity, unit)；语义缺失时返回 (None, None)。"""

    if not isinstance(channels_meta, list) or channel_index >= len(channels_meta):
        return None, None

    meta = channels_meta[channel_index]

    if not isinstance(meta, dict):
        return None, None

    return meta.get("quantity"), meta.get("unit")


def _efficiency_section(roles, time_data, values_data, channels_meta,
                        start_time: float, end_time: float) -> str:
    """渲染【效率分析】块（值、单位核对与符号说明都写清楚）。"""

    lines = ["", "【效率分析】"]
    lines.append("稳态窗口：%.6f s ～ %.6f s（时间加权平均，梯形积分）"
                 % (start_time, end_time))

    means: dict = {}
    unit_notes: list = []

    for role in EFFICIENCY_ROLE_ORDER:

        if role not in roles:
            continue

        index = roles[role]
        heading = "通道 %d，%s" % (index + 1,
                                   describe_channel_text(channels_meta, index))
        mean = _window_mean_weighted(time_data, values_data[index], start_time)

        if mean is None:
            lines.append("%s（%s）：稳态窗口内采样点不足，无法计算"
                         % (EFFICIENCY_LABELS[role], heading))
            lines.append("结论：效率无法计算（缺少有效功率数据）")
            return "\n".join(lines)

        means[role] = mean
        lines.append("%s（%s）：%.6f" % (EFFICIENCY_LABELS[role], heading, mean))

        expected = EFFICIENCY_EXPECTED_UNIT.get(role)
        _, unit = _efficiency_units(channels_meta, index)

        if unit and expected and str(unit) != expected:
            unit_notes.append("%s 的通道单位是 %s，该角色应为 %s"
                              "（请确认通道是否选对）"
                              % (EFFICIENCY_LABELS[role], unit, expected))

    if "vin" in means and "iin" in means:
        pin = means["vin"] * means["iin"]
    else:
        pin = means["pin"]

    if "vout" in means and "iout" in means:
        pout = means["vout"] * means["iout"]
    else:
        pout = means["pout"]

    lines.append("输入功率 Pin：%.6f" % pin)
    lines.append("输出功率 Pout：%.6f" % pout)

    if abs(pin) <= 1e-12:
        lines.append("效率 η（Pout/Pin×100）：无法计算（输入功率接近 0）")
    else:
        lines.append("效率 η（Pout/Pin×100）：%.4f %%" % (pout / pin * 100.0))

    lines.append("损耗 Ploss（Pin-Pout）：%.6f" % (pin - pout))

    if pin < 0 or pout < 0:
        lines.append("注意：输入/输出功率为负，说明该侧功率方向与角色假设相反"
                     "（例如被整流的回馈能量），此时效率数值需结合方向理解。")

    for note in unit_notes:
        lines.append("注意：%s" % note)

    lines.append("说明：效率按稳态窗口内的平均功率比计算，不含启动瞬态；"
                 "纹波与谐波的影响已包含在时间加权平均里。")

    return "\n".join(lines)


def _efficiency_hint(channels_meta, channel_count: int) -> str:
    """没给 efficiency 时，列出可用候选通道（不替调用方挑）。"""

    if not isinstance(channels_meta, list) or not channels_meta:
        return ""

    buckets = {"电压": [], "电流": [], "功率": []}

    for index, meta in enumerate(channels_meta[:channel_count]):

        if not isinstance(meta, dict):
            continue

        quantity = meta.get("quantity")

        if isinstance(quantity, str) and quantity in buckets:
            buckets[quantity].append(index)

    voltages, currents, powers = (buckets["电压"], buckets["电流"],
                                  buckets["功率"])

    forms = []

    if len(powers) >= 2:
        forms.append("efficiency=\"pin=<通道名>,pout=<通道名>\"（功率通道）")

    if len(voltages) >= 2 and len(currents) >= 2:
        forms.append("efficiency=\"vin=<通道名>,iin=<通道名>,"
                     "vout=<通道名>,iout=<通道名>\"（电压×电流）")

    if not forms:
        return ""

    candidates = voltages + currents + powers
    rows = "；".join(format_channel_heading(channels_meta, index)
                    for index in candidates)

    return ("\n\n【效率（本次未计算）】\n"
            "检测到 %d 个电压通道、%d 个电流通道、%d 个功率通道。"
            "本工具不会替你猜哪一路是输入侧、哪一路是输出侧，"
            "要算效率请显式点名：\n  %s\n候选：%s"
            % (len(voltages), len(currents), len(powers),
               "\n  或 ".join(forms), rows))


# ==================================================
# 3.4 瞬态指标（V7.6：超调 / 上升时间 / 调节时间 / 稳态误差）
# ==================================================

def _fmt_or_dash(value, unit: str = "", scale: float = 1.0,
                 digits: int = 6) -> str:
    """把可能为 None 的数值格式化；None 一律显示成「不可用」。"""

    if value is None:
        return "不可用"

    if isinstance(value, float) and not math.isfinite(value):
        return "不可用"

    try:
        return ("%." + str(digits) + "f%s") % (float(value) * scale, unit)

    except (TypeError, ValueError):
        return "不可用"


def _transient_section(channel_index: int, channels_meta, time_data: list,
                       values: list, reference: float, band_pct: float,
                       switching_frequency_hz: float) -> str:
    """生成【瞬态分析】文本块（V7.6）。

    基准值由调用方给（`reference`），因此任意一路通道都能算超调；
    算法本身来自 `agent/tuning/metrics.py::transient_metrics`，
    与整定引擎共用同一套开关周期低通与统计口径 —— 同一条波形，
    「整定报告里的超调」与「这里的超调」必须是同一个数。

    本函数只做格式化：一个数值都不自己算。
    """

    try:
        metrics_mod = _import_agent_module("agent.tuning.metrics")

    except Exception as exc:                                       # noqa: BLE001
        return ("\n\n【瞬态分析（本次未计算）】\n"
                "无法加载 agent.tuning.metrics（%s: %s）。\n"
                "瞬态指标必须与整定引擎共用同一套低通算法，"
                "本工具不会另写一套近似实现。\n"
                % (type(exc).__name__, exc))

    try:
        result = metrics_mod.transient_metrics(
            list(time_data), list(values), float(reference),
            band_pct=float(band_pct), fsw=float(switching_frequency_hz),
        )

    except Exception as exc:                                       # noqa: BLE001
        return ("\n\n【瞬态分析（本次未计算）】\n"
                "%s: %s\n" % (type(exc).__name__, exc))

    heading = format_channel_heading(channels_meta, channel_index)
    period_s = result["switch_period_s"]

    lines = [
        "",
        "【瞬态分析】",
        "通道：%s" % heading,
        "参考值：%.6f" % result["reference"],
        "判定带：±%.4g%%（%.6f ～ %.6f）"
        % (result["band_pct"], result["band_low"], result["band_high"]),
        "低通方式：按开关周期 %.3f us 做时间加权平均"
        "（与整定引擎同口径，共 %d 个周期点）"
        % (period_s * 1e6, result["lowpass_points"]),
        "上升时间（10%%→90%%）：%s"
        % _fmt_or_dash(result["rise_time_s"], " s"),
        "峰值：%.6f（超调 %.4f%%）"
        % (result["peak"], result["overshoot_pct"]),
        "调节时间（进入判定带并保持）：%s"
        % _fmt_or_dash(result["settle_s"], " s"),
        "稳态误差（末段 %.6f s 时间加权均值 - 参考值）：%.6f（%.4f%%）"
        % (result["tail_window_s"], result["ss_error"],
           result["ss_error_pct"]),
        "尾段低通峰峰：%s（%s）"
        % (_fmt_or_dash(result["lowpass_pp_tail"]),
           ("占参考值 %.4f%%，判为低频振荡"
            % result["lowpass_pp_tail_pct"])
           if result["oscillating"]
           else ("占参考值 %.4f%%，未判为低频振荡"
                 % result["lowpass_pp_tail_pct"])
           if result["lowpass_pp_tail_pct"] is not None
           else "无法判定"),
    ]

    if not result["settled_in_window"]:
        lines.append("注意：仿真窗口内没有稳定在判定带内，"
                     "调节时间只能作为下界使用。")

    for note in result.get("notes") or []:
        lines.append("注意：%s" % note)

    lines.append("说明：瞬态指标在开关周期低通序列上计算，"
                 "不把开关纹波当作超调或低频振荡；"
                 "超调 / 稳态误差按百分比相对参考值定义，"
                 "参考值应取目标值（例如 60 V、5 A）。")

    return "\n\n" + "\n".join(lines)


@mcp.tool()
def analyze_waveform(
    channel_index: int = 0,
    steady_window_s: float = 0.002,
    switching_frequency_hz: float = 20000.0,
    channel: str | None = None,
    efficiency: str | None = None,
    reference: float | None = None,
    band_pct: float = 2.0
) -> str:
    """
    分析最近一次仿真的指定输出通道。

    channel_index：通道索引，从0开始。
    steady_window_s：稳态分析窗口，默认最后2ms。
    switching_frequency_hz：开关频率，默认20kHz。
    channel：可选的信号名（V7.4）。给定时**按名选通道**并覆盖 channel_index，
             支持用测量元件名（如 "Am1"、"Vm2"）、Output 元件名（如 "Out1"）
             或物理量（"电流"/"电压"，仅在该物理量唯一时成立）。
             名字有歧义或找不到时直接报错并列出全部候选，不会猜一个。

    计算全程最大值、最小值、峰峰值；
    计算稳态算术平均值、时间加权平均值、时间加权 RMS、
    最大值、最小值、峰峰值；
    按开关周期计算每周期纹波。

    efficiency（V7.5）：可选，计算效率（Pin/Pout/η/损耗），在报告末尾追加
              【效率分析】块，已有数值行一个字都不改。
              两种写法（都不会替你猜通道）：
                * 角色式 "vin=Vm1,iin=Am1,vout=Vm2,iout=Am2"（电压×电流）
                  或 "pin=Wm1,pout=Wm2"（两个功率通道）
                * 位置式 "2,3,0,1"（依次是 vin, iin, vout, iout；每段可写索引
                  或通道名）
              不给 efficiency 时，只要通道语义里有 2 个电压 + 2 个电流
              （或 2 个功率）通道，报告末尾会列出候选通道供你点名。

    reference / band_pct（V7.6）：可选，给出参考值后追加【瞬态分析】块。
              reference 取目标值（例如母线 60 V、电流 5 A），必须是有限的非零数值；
              band_pct 是调节时间的判定带（±%，默认 2，须在 (0, 50)）。
              该块给出：上升时间（10%→90%）、峰值与超调、调节时间、
              稳态误差、尾段低频振荡判据。
              算法与 plecs_tune_pi 完全同源（agent/tuning/metrics.py::
              transient_metrics），所以同一条波形在两处的超调是同一个数。
              不给 reference 时这一块完全不出现。

    数值行的格式保持不变（agent/tuning/engine.py 依赖它解析浮点数），
    按名选通道只影响「取哪一路」，不影响指标算法；
    效率块与瞬态块都只是**追加**在报告末尾，不改变任何已有数值行。
    """

    global latest_simulation

    try:
        if latest_simulation is None:
            return "没有可分析的仿真数据，请先调用 simulate_model。"

        time_data = latest_simulation["time"]
        values_data = latest_simulation["values"]

        if not time_data:
            return "时间数组为空，无法分析。"

        if len(time_data) < 2:
            return "时间数组长度不足（少于 2 个采样点），无法分析。"

        channel_count = len(values_data)
        selection_note = None

        # ---------- V7.4：按名选通道（可选，覆盖 channel_index） ----------
        if channel is not None:

            # 历史记录（尤其 V7.3 之前保存的）常常没带通道语义。这里按需补算一次：
            # 只解析 .plecs，不碰 PLECS，也不改波形数据本身。
            # 用 channel_meta_note 作「已经试过一次」的标记，失败后不重复解析。
            if not _channel_meta_from_simulation(latest_simulation) \
                    and not latest_simulation.get("channel_meta_note"):
                attach_channel_semantics(latest_simulation)

            resolved, problem = resolve_channel_by_name(
                latest_simulation.get("channels"), channel, channel_count
            )

            if resolved is None:
                return problem

            channel_index = resolved
            selection_note = f"通道选择：按名 {channel!r} 命中通道 {resolved + 1}"

        if not isinstance(channel_index, int) or isinstance(channel_index, bool):
            return (
                "参数无效：channel_index 必须是整数。"
                "要按信号名选通道，请改用 channel 参数（例如 channel=\"Am1\"）。"
            )

        if channel_index < 0 or channel_index >= channel_count:
            return (
                f"通道索引无效。"
                f"当前共有 {channel_count} 个输出通道，"
                f"有效索引为 0～{channel_count - 1}。"
            )

        if steady_window_s <= 0:
            return "稳态分析窗口必须大于0。"

        if switching_frequency_hz <= 0:
            return "开关频率必须大于0。"

        # ---------- V7.6：瞬态指标的参考值与判定带校验 ----------
        # 只在给出 reference 时才需要，未给就完全不影响原有报告。
        reference_value = None

        if reference is not None:

            try:
                reference_value = float(reference)

            except (TypeError, ValueError):
                return (
                    f"参数无效：reference 必须是数值，收到 {reference!r}。"
                    "要算超调请给目标值（例如 reference=60 表示母线目标 60 V）。"
                )

            if not math.isfinite(reference_value):
                return (
                    f"参数无效：reference 必须是有限数值，收到 {reference!r}。"
                )

            if reference_value == 0.0:
                return (
                    "参数无效：reference 不能为 0。"
                    "超调与稳态误差按「相对参考值的百分比」定义，"
                    "参考值取 0 会让比值失去意义；"
                    "只看绝对值请用【稳态分析】里的平均值与峰峰值。"
                )

            try:
                band_value = float(band_pct)

            except (TypeError, ValueError):
                return (
                    f"参数无效：band_pct 必须是数值，收到 {band_pct!r}。"
                )

            if not (0.0 < band_value < 50.0):
                return (
                    f"参数无效：band_pct 必须在 (0, 50) 之间，收到 {band_pct!r}。"
                    "它表示调节时间的判定带（±%），常用 2 或 5。"
                )

            band_pct = band_value

        channel = values_data[channel_index]

        if not channel:
            return "指定通道没有有效数据。"

        if len(channel) != len(time_data):
            return (
                f"数据长度不一致：时间序列 {len(time_data)} 个点，"
                f"通道 {channel_index + 1} 有 {len(channel)} 个点。"
            )

        # ---------- V7.5：效率通道解析（可选，不给就完全不参与） ----------
        efficiency_roles = None

        if efficiency is not None:

            # 历史记录可能没带通道语义：按需补算一次，只解析 .plecs
            if not _channel_meta_from_simulation(latest_simulation) \
                    and not latest_simulation.get("channel_meta_note"):
                attach_channel_semantics(latest_simulation)

            efficiency_roles, problem = _parse_efficiency_spec(
                efficiency, latest_simulation.get("channels"), channel_count
            )

            if efficiency_roles is None:
                return problem

        # ------------------------------
        # 全程指标
        # ------------------------------

        full_min = min(channel)
        full_max = max(channel)
        full_pp = full_max - full_min

        # ------------------------------
        # 稳态窗口
        # ------------------------------

        end_time = time_data[-1]
        start_time = end_time - steady_window_s

        steady_data = [
            (t, v)
            for t, v in zip(time_data, channel)
            if t >= start_time
        ]

        if len(steady_data) < 2:
            return "稳态窗口内有效采样点不足，无法分析。"

        steady_time = [t for t, v in steady_data]
        steady_values = [v for t, v in steady_data]

        steady_min = min(steady_values)
        steady_max = max(steady_values)
        steady_mean = sum(steady_values) / len(steady_values)
        steady_pp = steady_max - steady_min

        # ------------------------------
        # 时间加权平均值与时间加权 RMS
        # 采用梯形积分，使用实际 Time 数组，
        # 不假设采样间隔相等
        # ------------------------------

        steady_t_start = steady_time[0]
        steady_t_end = steady_time[-1]
        steady_duration = steady_t_end - steady_t_start

        if steady_duration <= 0:
            return (
                "稳态窗口时间跨度为0（时间数组未递增），"
                "无法进行时间加权计算。"
            )

        integral_value = 0.0
        integral_square = 0.0

        for i in range(len(steady_time) - 1):

            dt = steady_time[i + 1] - steady_time[i]

            if dt <= 0:
                continue

            integral_value += (
                (steady_values[i] + steady_values[i + 1]) / 2.0 * dt
            )

            integral_square += (
                (steady_values[i] ** 2 + steady_values[i + 1] ** 2)
                / 2.0 * dt
            )

        steady_mean_weighted = integral_value / steady_duration

        rms_square = integral_square / steady_duration

        if rms_square < 0:
            return "时间加权 RMS 计算出现负值，数据异常。"

        steady_rms_weighted = rms_square ** 0.5

        # ------------------------------
        # 按开关周期计算纹波
        # ------------------------------

        period = 1.0 / switching_frequency_hz
        cycle_count = int(round(steady_window_s * switching_frequency_hz))

        if cycle_count <= 0:
            return "分析窗口内不足一个开关周期。"

        cycle_values = [[] for _ in range(cycle_count)]

        for t, v in steady_data:
            index = int((t - start_time) / period)

            if index < 0:
                continue

            if index >= cycle_count:
                index = cycle_count - 1

            cycle_values[index].append(v)

        cycle_ripples = []

        for values in cycle_values:
            if len(values) >= 2:
                cycle_ripples.append(max(values) - min(values))

        if cycle_ripples:
            ripple_mean = sum(cycle_ripples) / len(cycle_ripples)
            ripple_max = max(cycle_ripples)
            ripple_min = min(cycle_ripples)
        else:
            ripple_mean = 0
            ripple_max = 0
            ripple_min = 0

        # ------------------------------
        # 数据来源标识
        # ------------------------------

        source_run_id = latest_simulation.get("source_run_id")
        source_kind = latest_simulation.get("source_kind")

        if not source_run_id:
            source_desc = "未知（未记录 run_id）"

        else:
            kind_text = {
                "simulate": "本次新仿真",
                "load": "历史记录",
                "restore": "启动恢复"
            }.get(source_kind, "来源不明")

            source_desc = f"{kind_text}（{source_run_id}）"

        # ------------------------------
        # 通道语义（V7.3）
        #
        # 注意：只改报告头部的说明，数值行格式保持原样 ——
        # agent/tuning/engine.py 依赖 `平均值（采样点算术平均）：` 这类前缀
        # 解析浮点数，往数值后面加后缀会把整定引擎一起弄坏。
        # ------------------------------

        channel_meta = latest_simulation.get("channels")
        channel_unit = None

        if isinstance(channel_meta, list) and channel_index < len(channel_meta):
            meta = channel_meta[channel_index]

            if isinstance(meta, dict):
                channel_unit = meta.get("unit")

        if channel_unit:
            unit_line = f"单位：{channel_unit}（下列数值均为此单位）\n"
        else:
            unit_line = "单位：未知（通道语义未确定，原因见 simulate_model 的输出）\n"

        selection_line = f"{selection_note}\n" if selection_note else ""

        # ------------------------------
        # 效率分析（V7.5，可选）
        #
        # 只是往报告末尾追加文本块：上面所有数值行的格式一个字都不动，
        # 因为 agent/tuning/engine.py 依赖那些前缀解析浮点数。
        # ------------------------------

        if efficiency_roles is not None:
            efficiency_text = _efficiency_section(
                efficiency_roles, time_data, values_data,
                latest_simulation.get("channels"), start_time, end_time
            )

        elif efficiency is None:
            efficiency_text = _efficiency_hint(
                latest_simulation.get("channels"), channel_count
            )

        else:
            efficiency_text = ""

        # ------------------------------
        # 瞬态分析（V7.6，可选）
        #
        # 与效率块同样是**追加**：上面的数值行一个字都不动。
        # 未给 reference 时连标题都不出现，历史输出的字节保持一致。
        # ------------------------------

        if reference_value is not None:
            transient_text = _transient_section(
                channel_index, channel_meta, time_data, channel,
                reference_value, band_pct, switching_frequency_hz
            )

        else:
            transient_text = ""

        # ------------------------------
        # 生成报告
        # ------------------------------

        return (
            f"模型：{latest_simulation['model_name']}\n"
            f"分析通道：{channel_index + 1}"
            f"（{describe_channel_text(channel_meta, channel_index)}）\n"
            f"{selection_line}"
            f"{unit_line}"
            f"数据来源：{source_desc}\n"
            f"\n【全程分析】\n"
            f"最大值：{full_max:.6f}\n"
            f"最小值：{full_min:.6f}\n"
            f"峰峰值：{full_pp:.6f}\n"
            f"\n【稳态分析】\n"
            f"分析区间：{start_time:.6f} s ～ {end_time:.6f} s\n"
            f"采样点数：{len(steady_data)}\n"
            f"平均值（采样点算术平均）：{steady_mean:.6f}\n"
            f"时间加权平均值（梯形积分）：{steady_mean_weighted:.6f}\n"
            f"时间加权 RMS（梯形积分）：{steady_rms_weighted:.6f}\n"
            f"最大值：{steady_max:.6f}\n"
            f"最小值：{steady_min:.6f}\n"
            f"峰峰值：{steady_pp:.6f}\n"
            f"\n【周期纹波分析】\n"
            f"开关频率：{switching_frequency_hz:.2f} Hz\n"
            f"开关周期：{period * 1e6:.3f} us\n"
            f"计划周期数：{cycle_count}\n"
            f"有效周期数：{len(cycle_ripples)}\n"
            f"平均周期纹波：{ripple_mean:.6f}\n"
            f"最大周期纹波：{ripple_max:.6f}\n"
            f"最小周期纹波：{ripple_min:.6f}\n"
            f"\n注意：PLECS采用自适应步长，"
            "周期纹波是当前采样点的最大值减最小值，"
            "可能漏掉周期内实际峰值。"
            "算术平均按采样点等权计算；"
            "时间加权平均值与时间加权 RMS 按梯形积分、"
            "基于实际 Time 数组计算，不假设采样间隔相等。"
        ) + transient_text + efficiency_text

    except Exception as exc:
        return f"波形分析失败：{type(exc).__name__}: {exc}"


# ==================================================
# 4.1 历史仿真记录
# ==================================================

@mcp.tool()
def list_simulation_runs() -> str:
    """
    扫描 results/runs 目录，按时间倒序列出历史仿真记录。

    每条记录包含 run_id、模型名、保存时间、采样点数、通道数、
    MaxStep 与文件路径；不返回 time / values 数组，避免结果过大。
    若该记录保存时带过通道语义（channels），额外显示一行
    「通道语义」，例如「通道 1（电流, A；来源 Am1）」。
    目录不存在时返回空列表提示，损坏文件跳过并给出警告。
    """

    try:
        entries, warnings = _scan_runs()

    except Exception as exc:
        return f"扫描失败：{type(exc).__name__}: {exc}"

    if not entries and not warnings:
        return f"暂无历史仿真记录（目录不存在或为空）：{RUNS_DIR}"

    lines = [f"历史仿真记录：共 {len(entries)} 条（按时间倒序）"]
    lines.append("=" * 64)

    for index, entry in enumerate(entries, 1):

        max_step = entry.get("max_step_s")

        if isinstance(max_step, (int, float)):
            max_step_text = f"{max_step:.3e} s"
        else:
            max_step_text = "未记录"

        lines.append(f"[{index}] run_id      : {entry.get('run_id')}")
        lines.append(f"    模型        : {entry.get('model_name')}")
        lines.append(f"    保存时间    : {entry.get('saved_at')}")
        lines.append(f"    采样点数    : {entry.get('sample_count')}")
        lines.append(f"    通道数      : {entry.get('channel_count')}")

        channel_meta = entry.get("channels")

        if isinstance(channel_meta, list) and channel_meta:
            lines.append(
                "    通道语义    : "
                + "；".join(
                    format_channel_heading(channel_meta, position)
                    for position in range(len(channel_meta))
                )
            )

        lines.append(f"    MaxStep     : {max_step_text}")

        start_time = entry.get("time_start_s")
        end_time = entry.get("time_end_s")

        if isinstance(start_time, (int, float)) \
                and isinstance(end_time, (int, float)):
            lines.append(
                f"    仿真区间    : {start_time:.6f} s ～ "
                f"{end_time:.6f} s"
            )

        lines.append(f"    文件        : {entry.get('path')}")
        lines.append("-" * 64)

    lines.append("=" * 64)

    if warnings:
        lines.append(f"警告（{len(warnings)} 个文件被跳过）：")
        for warning in warnings:
            lines.append(f"  - {warning}")

    return "\n".join(lines)


@mcp.tool()
def load_simulation_run(run_id: str) -> str:
    """
    按 run_id 加载历史仿真记录到内存 latest_simulation，
    加载成功后可直接调用 analyze_waveform 分析该历史波形。

    流程为「先读取 → 再校验 → 最后一次性替换」，
    任一步失败都不会修改当前内存数据，也不会写任何文件。
    """

    global latest_simulation

    try:
        path = _resolve_run_path(run_id)

        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)

        # V8.0：新记录把波形放在同名 .npz 里，这里合并回来；
        # 旧记录（内联数组）原样通过
        payload = _read_payload_with_arrays(path, payload)

        simulation = _validate_run_payload(payload, run_id)

        # 在局部变量内构造完整对象，赋值前不再追加字段
        simulation["source_run_id"] = run_id
        simulation["source_kind"] = "load"

    except Exception as exc:
        return (
            f"加载失败：{type(exc).__name__}: {exc}\n"
            "当前内存中的仿真数据保持不变。"
        )

    # 全部校验通过后，才一次性替换内存数据
    latest_simulation = simulation

    time_data = simulation["time"]
    values_data = simulation["values"]
    max_step = simulation["max_step_s"]

    if isinstance(max_step, (int, float)):
        max_step_text = f"{max_step:.3e} s"
    else:
        max_step_text = "未记录"

    stop_time = simulation.get("stop_time_s")

    if isinstance(stop_time, (int, float)):
        stop_time_text = f"{stop_time:.6f} s（SolverOpts.TimeSpan 覆盖）"
    else:
        stop_time_text = "未记录（按模型自身参数运行）"

    print(
        "[PLECS Agent] 已加载历史记录："
        f"{run_id}，采样点数 {len(time_data)}，"
        f"通道数 {len(values_data)}"
    )

    # 通道语义（V7.3）：历史记录里带了就展示，没带就如实说没带
    channel_meta = simulation.get("channels")
    channel_lines = ""

    if isinstance(channel_meta, list) and channel_meta:
        channel_lines = (
            "\n通道语义：\n"
            + "\n".join(
                "  " + format_channel_heading(channel_meta, index)
                for index in range(len(channel_meta))
            )
            + "\n"
        )

    elif simulation.get("channel_meta_note"):
        channel_lines = f"\n通道语义：{simulation['channel_meta_note']}\n"

    else:
        channel_lines = "\n通道语义：未记录（该记录没有附带的通道说明）\n"

    return (
        f"已加载历史仿真记录\n"
        f"run_id      : {run_id}\n"
        f"模型        : {simulation['model_name']}\n"
        f"采样点数    : {len(time_data)}\n"
        f"通道数      : {len(values_data)}\n"
        f"仿真区间    : {time_data[0]:.6f} s ～ {time_data[-1]:.6f} s\n"
        f"MaxStep     : {max_step_text}\n"
        f"仿真时长    : {stop_time_text}\n"
        f"文件        : {path}\n"
        f"{channel_lines}"
        "\n说明：内存中的 latest_simulation 已替换为这条历史记录，"
        "可直接调用 analyze_waveform。\n"
        "      磁盘上的 latest_simulation.json 未被修改，"
        "也未新建任何历史归档。"
    )


# ==================================================
# 4.2 波形可视化
# ==================================================

def _setup_plot_fonts() -> None:
    """
    为 matplotlib 配置中文字体（仅执行一次）。
    优先使用微软雅黑/黑体，找不到时保留默认字体（中文可能显示为方框）。
    """

    global _cjk_font_ready

    if _cjk_font_ready:
        return

    _cjk_font_ready = True

    candidates = [
        (r"C:\Windows\Fonts\msyh.ttc", "Microsoft YaHei"),
        (r"C:\Windows\Fonts\simhei.ttf", "SimHei"),
        (r"C:\Windows\Fonts\simsun.ttc", "SimSun")
    ]

    for font_path, font_name in candidates:

        if not os.path.isfile(font_path):
            continue

        try:
            from matplotlib import font_manager
            font_manager.fontManager.addfont(font_path)

        except Exception:
            continue

        matplotlib.rcParams["font.sans-serif"] = [font_name, "DejaVu Sans"]
        matplotlib.rcParams["axes.unicode_minus"] = False
        return


def _new_waveform_filename() -> str:
    """
    生成唯一图片路径：wave_YYYYmmdd_HHMMSS_<uuid6>.png。
    与已有文件冲突时重新生成，最多重试 WAVEFORM_NAME_MAX_ATTEMPTS 次。
    """

    for _ in range(WAVEFORM_NAME_MAX_ATTEMPTS):

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"wave_{stamp}_{uuid.uuid4().hex[:6]}.png"
        target_path = os.path.join(WAVEFORMS_DIR, filename)

        if not os.path.exists(target_path):
            return target_path

    raise RuntimeError(
        f"连续 {WAVEFORM_NAME_MAX_ATTEMPTS} 次生成的图片文件名均已存在"
    )


def _downsample_indices(count: int, max_points: int) -> list[int]:
    """
    返回等间隔抽稀后的索引列表，始终保留首尾点。
    count <= max_points 时返回全部索引（不抽稀）。
    """

    if count <= max_points:
        return list(range(count))

    if max_points < 2:
        return [0, count - 1]

    step = (count - 1) / (max_points - 1)

    indices = []

    for position in range(max_points):

        index = int(round(position * step))

        if index > count - 1:
            index = count - 1

        if not indices or index != indices[-1]:
            indices.append(index)

    indices[0] = 0
    indices[-1] = count - 1

    return indices


def _atomic_save_figure(fig, target_path: str) -> str:
    """
    原子化保存图片：先写同目录临时文件，成功后用 os.replace 替换。
    目标已存在时抛出 FileExistsError（不覆盖旧图）；失败时清理临时文件。
    """

    target_dir = os.path.dirname(target_path) or "."

    os.makedirs(target_dir, exist_ok=True)

    fd, tmp_path = tempfile.mkstemp(
        dir=target_dir,
        prefix="." + os.path.basename(target_path) + "_",
        suffix=".png"
    )

    os.close(fd)

    try:
        fig.savefig(tmp_path, format="png", dpi=PLOT_DPI, bbox_inches="tight")

        if os.path.exists(target_path):
            raise FileExistsError(f"图片文件已存在，拒绝覆盖：{target_path}")

        os.replace(tmp_path, target_path)

    except Exception:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise

    return target_path


@mcp.tool(structured_output=False)
def plot_waveform(
    channel_index: int = 0,
    start_time_s: float | None = None,
    end_time_s: float | None = None,
    max_points: int = DEFAULT_PLOT_MAX_POINTS,
    title: str | None = None
) -> list:
    """
    把内存中最近一次仿真数据的指定通道绘制成 PNG 图片。

    channel_index：通道索引，从 0 开始。
    start_time_s / end_time_s：可选绘图时间区间，缺省为数据起止；
                              超出数据范围时自动裁剪，不交换起止顺序。
    max_points：最多绘制点数，默认 10000，取值范围 >= 2；
                超出时按索引等间隔抽稀并保留首尾点。
    title：可选图片标题；缺省包含模型名、数据来源与 run_id。

    返回 [TextContent]，仅含文本信息与图片绝对路径；
    图片二进制不再通过 MCP 返回，请用 read_files 读取该 PNG 查看波形。
    """

    global latest_simulation

    if latest_simulation is None:
        return [TextContent(
            type="text",
            text=(
                "没有可绘制的仿真数据，"
                "请先调用 simulate_model 或 load_simulation_run。"
            )
        )]

    time_data = latest_simulation.get("time") or []
    values_data = latest_simulation.get("values") or []

    if not isinstance(time_data, list) or not time_data:
        return [TextContent(
            type="text",
            text="仿真数据的时间数组为空，无法绘图。"
        )]

    if not isinstance(values_data, list) or not values_data:
        return [TextContent(
            type="text",
            text="仿真数据没有输出通道，无法绘图。"
        )]

    if channel_index < 0 or channel_index >= len(values_data):
        return [TextContent(
            type="text",
            text=(
                f"通道索引无效。当前共有 {len(values_data)} 个输出通道，"
                f"有效索引为 0～{len(values_data) - 1}。"
            )
        )]

    channel = values_data[channel_index]

    if not isinstance(channel, list) or not channel:
        return [TextContent(
            type="text",
            text=f"通道 {channel_index + 1} 没有有效数据，无法绘图。"
        )]

    if len(channel) != len(time_data):
        return [TextContent(
            type="text",
            text=(
                f"数据长度不一致：时间序列 {len(time_data)} 个点，"
                f"通道 {channel_index + 1} 有 {len(channel)} 个点。"
            )
        )]

    if max_points < 2:
        return [TextContent(
            type="text",
            text="max_points 必须大于等于 2。"
        )]

    data_start = float(time_data[0])
    data_end = float(time_data[-1])

    try:
        start_time = data_start if start_time_s is None else float(start_time_s)
        end_time = data_end if end_time_s is None else float(end_time_s)

    except (TypeError, ValueError):
        return [TextContent(
            type="text",
            text="start_time_s / end_time_s 必须是数值。"
        )]

    if start_time < data_start:
        start_time = data_start
    if start_time > data_end:
        start_time = data_end
    if end_time < data_start:
        end_time = data_start
    if end_time > data_end:
        end_time = data_end

    if start_time >= end_time:
        return [TextContent(
            type="text",
            text=(
                f"绘图时间区间无效：起始 {start_time:.6f} s "
                f">= 结束 {end_time:.6f} s"
                f"（数据范围 {data_start:.6f} ～ {data_end:.6f} s）。"
            )
        )]

    window_time = []
    window_value = []

    for time_point, value in zip(time_data, channel):

        if start_time <= time_point <= end_time:
            window_time.append(time_point)
            window_value.append(value)

    if len(window_time) < 2:
        return [TextContent(
            type="text",
            text="所选时间区间内有效采样点不足 2 个，无法绘图。"
        )]

    original_points = len(window_time)

    indices = _downsample_indices(original_points, max_points)

    plot_time = [window_time[index] for index in indices]
    plot_value = [window_value[index] for index in indices]

    drawn_points = len(plot_time)

    model_name = latest_simulation.get("model_name") or "unknown"
    source_kind = latest_simulation.get("source_kind") or "unknown"
    source_run_id = latest_simulation.get("source_run_id") or "未记录"

    # 通道语义（V7.3）：标题、纵轴、返回文本共用同一套写法
    channel_meta = latest_simulation.get("channels")
    channel_desc = describe_channel_text(channel_meta, channel_index)
    channel_unit = None

    if isinstance(channel_meta, list) and channel_index < len(channel_meta):
        meta = channel_meta[channel_index]

        if isinstance(meta, dict):
            channel_unit = meta.get("unit")

    y_label = f"幅值 ({channel_unit})" if channel_unit else "幅值（单位未知）"

    if title:
        plot_title = title
    else:
        plot_title = (
            f"{model_name} | 通道 {channel_index + 1}：{channel_desc} | "
            f"{source_kind} | {source_run_id}"
        )

    subtitle = (
        f"区间 {plot_time[0]:.6f} ～ {plot_time[-1]:.6f} s | "
        f"原始 {original_points} 点 | 绘制 {drawn_points} 点"
    )

    figure = None

    try:
        _setup_plot_fonts()

        os.makedirs(WAVEFORMS_DIR, exist_ok=True)

        target_path = _new_waveform_filename()

        figure = Figure(figsize=PLOT_FIGSIZE, dpi=PLOT_DPI)
        FigureCanvasAgg(figure)

        axes = figure.add_subplot(111)

        # 预留底部空间，避免 X 轴标签与底部注记重叠
        figure.subplots_adjust(bottom=0.26)

        axes.plot(plot_time, plot_value, linewidth=0.9, color="#1f77b4")
        axes.set_xlabel("时间 (s)")
        axes.set_ylabel(y_label)
        axes.grid(True, linestyle=":", linewidth=0.6)
        axes.set_title(plot_title, fontsize=11)
        figure.text(0.5, 0.015, subtitle, ha="center", va="bottom", fontsize=8)

        _atomic_save_figure(figure, target_path)

    except Exception as exc:
        return [TextContent(
            type="text",
            text=f"绘图失败：{type(exc).__name__}: {exc}"
        )]

    finally:
        if figure is not None:
            try:
                figure.clear()
            except Exception:
                pass

    return [
        TextContent(
            type="text",
            text=(
                f"波形图片已生成\n"
                f"模型：{model_name}\n"
                f"通道：{channel_index + 1}（{channel_desc}）\n"
                f"数据来源：{source_kind}（{source_run_id}）\n"
                f"绘图区间：{plot_time[0]:.6f} s ～ {plot_time[-1]:.6f} s\n"
                f"原始点数：{original_points}\n"
                f"实际绘制点数：{drawn_points}\n"
                f"图片文件：{target_path}\n"
                f"\n图片已保存。请使用 Cline 原生 read_files 工具读取上述 PNG 路径，"
                f"以便在对话中查看波形。"
            )
        )
    ]


# ==================================================
# 6. 电路图观察（V7.0，只读）
# ==================================================
#
# 背景：V4（PI 自主整定）、V5（元件放置 / 连线 / 拓扑生成）、
# V6（PLECS 窗口识别与截图）三套能力此前都只存在于 agent/ 包的
# CLI 与模块里，MCP 层调不到，因此无法在对话中直接使用。
# 本节把其中**纯只读**的部分暴露成工具，先打通「看得见、看得懂」：
#   - plecs_inspect_schematic：解析 .plecs，列出元件 / 参数 / 电气连接；
#   - plecs_screenshot       ：截当前 PLECS 窗口，用于图像核对；
#   - plecs_theory_pi        ：纯公式算 PI 初值，不依赖 PLECS / 仿真。
#
# 三条硬约束（与既有 7 个工具保持一致）：
#   1. 本节工具都不写模型文件，不调用 plecs.set / save / simulate，
#      也不激活、移动、缩放任何窗口；
#   2. 惰性导入 agent 包，并把导入期间的 stdout 全部重定向到 stderr。
#      agent/__init__.py 会连带拉起 agent_loop / llm_client，
#      任何一次 print 到 stdout 都会破坏 MCP 的 stdio 协议
#      （客户端表现为 "Failed to parse JSONRPC message from server"）；
#   3. 入参先校验、异常一律转成中文说明返回，绝不向上抛。

# agent 包根目录（server/ 的兄弟目录，导入前必须进 sys.path）
# 已在文件头按本文件位置推导出 AGENT_ROOT，这里不再重复写死盘符路径。

# 原理图相关输出目录
# 生成的 .plecs 一律落 results\TEST（用户指定：电路只建在这里，不散落到别处）；
# 该目录下的 agent_test1.plecs 是空画布模型，可直接当 template_model 用。
TEST_DIR = os.path.join(RESULTS_DIR, "TEST")
GUI_DIR = os.path.join(RESULTS_DIR, "gui")

# 单次 inspect 最多列出的元件数（防止超大模型把回答撑爆）
MAX_INSPECT_COMPONENTS = 300

# 单个参数值在文本里的最大显示长度（Scope 等元件带长 base64 子块）
MAX_PARAMETER_TEXT = 48


def _import_agent_module(dotted_name: str):
    """惰性导入 agent 子模块，并保证不会向 stdout 写任何内容。

    stdout 是 MCP 的协议通道，agent 包在被导入时会拉起
    agent_loop / llm_client，因此这里用 redirect_stdout 兜底：
    任何意外输出都改道 stderr，不会污染 JSON-RPC 报文。
    """

    if AGENT_ROOT not in sys.path:
        sys.path.insert(0, AGENT_ROOT)

    with contextlib.redirect_stdout(sys.stderr):
        return importlib.import_module(dotted_name)


class _LocalMCPToolClient:
    """把本进程已注册的工具包装成 MCPToolClient 的接口。

    整定引擎（agent/tuning/bridge.py::PlecsBridge）默认用 MCPToolClient
    另起一个 MCP Server 子进程来调工具。当整定由 MCP Server 自己发起时，
    再起子进程既慢、又会在 stdio 上叠一层；这里直接把调用转发到本模块的
    函数，顺带共享 latest_simulation 内存（整定结束后能直接 plot/analyze）。

    只暴露整定引擎真正用到的四个工具，避免这个通道被顺手扩大成任意调用口。
    """

    ALLOWED_TOOLS = ("get_component", "set_component_parameters",
                     "simulate_model", "analyze_waveform")

    def __init__(self) -> None:
        self._closed = False

    @property
    def tool_names(self) -> list[str]:
        """与 MCPToolClient.tool_names 同形，供 bridge 打日志。"""

        return list(self.ALLOWED_TOOLS)

    async def call_tool(self, name: str, arguments: dict) -> str:
        """同步工具函数转成 awaitable 调用，返回语义与 MCPToolClient 一致。

        MCPToolClient 在工具 isError 时给文本加 `[工具返回错误]` 前缀，
        PlecsBridge 依赖这个前缀判定失败，因此这里保持相同约定。
        """

        if self._closed:
            return "[工具返回错误] 本地工具通道已关闭"

        if name not in self.ALLOWED_TOOLS:
            return (
                f"[工具返回错误] 本地通道不允许调用 {name}；"
                f"允许：{', '.join(self.ALLOWED_TOOLS)}"
            )

        handler = _LOCAL_TOOL_HANDLERS.get(name)

        if handler is None:
            return f"[工具返回错误] 本地通道没有 {name} 的实现"

        try:
            # 工具内部是阻塞的 XML-RPC 与数值计算，放线程里别占住事件循环
            return await asyncio.to_thread(handler, **arguments)

        except TypeError as exc:
            return f"[工具返回错误] {name} 参数不匹配：{exc}"

        except Exception as exc:                                   # noqa: BLE001
            return f"[工具返回错误] {name} 异常：{type(exc).__name__}: {exc}"

    async def close(self) -> None:
        """通道属于 MCP Server 进程本身，这里只置标志，不真关任何东西。"""

        self._closed = True


def _clip_parameter_text(value: str) -> str:
    """截断过长的参数值，保留可读前缀。"""

    text = str(value)

    if len(text) <= MAX_PARAMETER_TEXT:
        return text

    return text[:MAX_PARAMETER_TEXT] + "…"


def _validate_plecs_path(model_file: str) -> str:
    """校验 .plecs 路径合法可读，返回绝对路径；不合法时抛 ValueError。"""

    if not isinstance(model_file, str) or not model_file.strip():
        raise ValueError("model_file 不能为空，请给出 .plecs 文件的绝对路径")

    path = os.path.abspath(model_file.strip())

    if not path.lower().endswith(".plecs"):
        raise ValueError(
            f"model_file 必须是 .plecs 文件，收到：{os.path.basename(path)}"
        )

    if not os.path.isfile(path):
        raise ValueError(f"文件不存在：{path}")

    return path


@mcp.tool()
def plecs_inspect_schematic(model_file: str) -> str:
    """
    只读解析一个 .plecs 文件，列出元件清单、参数、坐标与电气连接。

    不需要 PLECS 正在运行，也不修改文件内容与 PLECS 会话状态。
    作用是"读懂电路图"：先确认元件名与端子拓扑，
    再去调用 get_component / set_component_parameters / simulate_model。

    model_file：.plecs 文件的绝对路径，
                例如 D:\\PLECS4.7.5\\projects\\BUCK.plecs
    """

    try:
        path = _validate_plecs_path(model_file)

    except ValueError as exc:
        return f"参数无效：{exc}"

    try:
        placer = _import_agent_module("agent.plecs.component_placer")

        components = placer.list_components(path)
        nets = placer.connection_map(path)
        summary = placer.describe_model(path)

    except Exception as exc:
        return f"解析失败：{type(exc).__name__}: {exc}"

    lines = [f"文件：{path}", f"摘要：{summary}", ""]

    # ---------- 元件清单 ----------
    shown = components[:MAX_INSPECT_COMPONENTS]
    lines.append(f"元件（共 {len(components)} 个，显示 {len(shown)} 个）")

    for index, block in enumerate(shown, start=1):
        x, y = block.position
        head = (
            f"  {index:>3}. {block.name}  <{block.component_type}>  @({x},{y})"
        )

        if block.rotation is not None:
            head += f"  rotation={block.rotation}"

        lines.append(head)

        if block.parameters:
            rendered = "，".join(
                f"{name}={_clip_parameter_text(value).replace(chr(10), ' ')}"
                for name, value in block.parameters
            )
            lines.append(f"       {rendered}")

        else:
            lines.append("       （无参数）")

    if len(components) > len(shown):
        lines.append(
            f"  … 其余 {len(components) - len(shown)} 个元件已省略"
            f"（单次上限 {MAX_INSPECT_COMPONENTS}）"
        )

    # ---------- 电气连接 ----------
    lines.append("")
    lines.append("电气连接（端子 → 对端端子）")

    link_count = 0

    for name in sorted(nets):
        terminals = nets[name] or {}

        for terminal in sorted(terminals, key=str):
            for link in terminals[terminal]:
                link_count += 1
                lines.append(
                    f"  {name}.{terminal} → "
                    f"{link.get('to')}.{link.get('to_terminal')}"
                )

    if link_count == 0:
        lines.append("  （没有记录到连线，可能是空画布或纯信号模型）")

    lines.append("")
    lines.append(
        "提示：上面的元件名可直接用于 get_component，"
        "写法为「模型名/元件名」，例如 双向DCDC/R4。"
    )

    return "\n".join(lines)


@mcp.tool()
def plecs_lint_schematic(
    model_file: str,
    outbound_limit: int = 100,
    overlap_gap: int = 20,
    rules: str = "",
    as_json: bool = False
) -> str:
    """
    只读检查 .plecs 原理图的连线几何（V7.8）：**不开 PLECS、不截图**。

    为什么需要它：实测（PLECS 4.7.5）分叉连线若没有主干 `Points`，PLECS 会写出
    `Points [565, 0; 0, 0]` 这种退化折点，图上就会出现贯穿全图的幽灵线。
    这类问题在截图上是\"图坏了\"，在文件里是可判定的几何异常——所以能在载入前查出来。

    规则：
      R1 分叉没有主干折点（error，幽灵线根因）
      R2 折点远在两端元件包络之外（warning，退化折点残留）
      R3 同一端子被多条连线引用（error，PLECS 载入直接报错）
      R4 同一连线既有 DstComponent 又有 Branch（error，载入报错）
      R5 折线出现斜线段（error，走线必须正交）
      R6 相邻折点重合（info）
      R7 两个元件中心几乎重合（warning）

    model_file      ：.plecs 绝对路径
    outbound_limit  ：R2 的包络容差（模型单位，默认 100）
    overlap_gap     ：R7 的中心最小间距（默认 20）
    rules           ：只跑指定规则，如 \"R1,R3\"；缺省全跑
    as_json         ：返回 JSON 而不是文本报告
    """

    try:
        path = _validate_plecs_path(model_file)

    except ValueError as exc:
        return f"参数无效：{exc}"

    try:
        lint = _import_agent_module("agent.plecs.lint")

    except Exception as exc:
        return f"检查模块加载失败：{type(exc).__name__}: {exc}"

    selected = [item.strip().upper() for item in str(rules or "").split(",")
                if item.strip()] or None

    try:
        report = lint.lint_model(path,
                                 outbound_limit=int(outbound_limit),
                                 overlap_gap=int(overlap_gap),
                                 rules=selected)

    except Exception as exc:
        return f"检查失败：{type(exc).__name__}: {exc}"

    if as_json:
        return json.dumps(report.as_dict(), ensure_ascii=False, indent=2)

    return "\n".join([report.describe(), "", "规则说明：", lint.describe_rules()])


@mcp.tool()
def plecs_style_schematic(
    model_file: str,
    aspect_min: float | None = None,
    row_pitch_max: float | None = None,
    show_guide: bool = False,
    as_json: bool = False
) -> str:
    """
    只读度量 .plecs 原理图的**排版风格**（V7.9）：不开 PLECS、不截图。

    与 plecs_lint_schematic 互补：lint 查「会不会坏」（error，会画出幽灵线/载入报错），
    本工具查「好不好看」（warning/info，人读起来累不累）。

    判据来源：2026-11-09 用户手工重排《单相全桥整流_layout.plecs》后的逐坐标对比。
    同一份电路电气完全相同（仿真逐位一致），差别全在排版上：
      内容宽高比   1.17 → 1.65   （≥1.4 才能一屏看全）
      控制区首排    y=880 → 625   （折进功率区下方的空白凹槽，不要排在正下方）
      控制区主排距  300 → 180     （排距别超过 260）
      Vref 进 Σ     上方竖落 → 同列横入（能横就不竖）

      S1 内容宽高比 < 下限（warning）
      S2 相邻「多元件排」间距过大（warning）
      S3 整宽空白带过高（info）
      S4 测量元件上 Out/Scope/Goto 堆叠间距不合适（info）
      S5 分叉竖直落差过大（info）
      S6 坐标不是 5 的倍数（info，人工拖拽/对齐会打滑）

    model_file     ：.plecs 绝对路径
    aspect_min     ：覆盖 S1 的宽高比下限（缺省 1.4）
    row_pitch_max  ：覆盖 S2 的排距上限（缺省 260）
    show_guide     ：额外打印 10 条排版约定（下次生成前先读它）
    as_json        ：返回 JSON 而不是文本报告
    """

    try:
        path = _validate_plecs_path(model_file)

    except ValueError as exc:
        return f"参数无效：{exc}"

    try:
        style = _import_agent_module("agent.plecs.layout_style")

    except Exception as exc:
        return f"排版模块加载失败：{type(exc).__name__}: {exc}"

    overrides = {}

    if aspect_min is not None:
        overrides["aspect_min"] = float(aspect_min)

    if row_pitch_max is not None:
        overrides["row_pitch_max"] = float(row_pitch_max)

    try:
        report = style.check_style(path, **overrides)

    except Exception as exc:
        return f"排版检查失败：{type(exc).__name__}: {exc}"

    if as_json:
        return json.dumps(report.as_dict(), ensure_ascii=False, indent=2)

    lines = [report.describe()]

    if show_guide:
        lines.extend(["", style.style_guide()])

    return "\n".join(lines)


@mcp.tool()
def plecs_screenshot(
    file_name: str | None = None,
    title_contains: str | None = None
) -> str:
    """
    截取 PLECS 窗口，保存为 PNG 并返回绝对路径。

    这是"用眼睛核对电路图"的入口：拿到路径后可用 read_files 直接看图。
    纯只读——不激活、不还原、不移动窗口，也不打开任何模型；
    若目标窗口处于最小化状态或不可见，本工具会如实报错而不会替你还原窗口。

    什么时候**不该**用它（V7.10 补，实测教训）
    ------------------------------------------
    PLECS 4.7 打开模型时视图恒为 1:1 且停在画布左上角，键盘/滚轮事件送不进
    Qt 窗口，所以"截图缩小看全图"这条路不成立——反复截图 + 点 View 菜单 +
    Esc 关模态全是无效动作（实测白耗 4 分钟）。

    判断整图布局请改用结构化工具，它们都是秒级且不依赖窗口状态：
      plecs_inspect_schematic / plecs_lint_schematic / plecs_style_schematic
      results\\gui\\draw_layout.py（自绘布局图）

    截图只留给**像素级局部确认**：符号长什么样、端子朝哪边、标签有没有压线。

    file_name      ：可选文件名（不含目录），缺省按时间戳生成 plecs_<时间>.png。
    title_contains ：按标题关键字选窗口（不区分大小写）。
                     缺省抓面积最大的 PLECS 主窗口；同时开着多个模型时，
                     用它指定要截哪一个（例如 "v71_demo_buck"、"Diagnostics"）。
    """

    try:
        gui = _import_agent_module("agent.plecs.gui_session")

    except Exception as exc:
        return f"截图模块加载失败：{type(exc).__name__}: {exc}"

    # ---------- 定位窗口 ----------
    if title_contains is not None and str(title_contains).strip():
        keyword = str(title_contains).strip().lower()

        try:
            windows = gui.list_plecs_windows()

        except Exception as exc:                                   # noqa: BLE001
            return f"枚举 PLECS 窗口失败：{type(exc).__name__}: {exc}"

        matched = [
            window for window in windows
            if keyword in (window.title or "").lower()
        ]

        if not matched:
            available = "、".join(
                f"{window.title!r}({window.width}x{window.height})"
                for window in windows
            ) or "（没有找到任何 PLECS 窗口）"

            return (
                f"没有标题包含 {title_contains!r} 的 PLECS 窗口。\n"
                f"当前 PLECS 窗口：{available}"
            )

        # 面积最大的优先；全部最小化时也照样报错，交回原有语义
        info = max(matched, key=lambda window: window.area)

        if info.minimized:
            return (
                f"标题包含 {title_contains!r} 的窗口处于最小化状态：{info.title!r}\n"
                "处理方式：把该窗口恢复显示后重试"
                "（本工具只读观察，不会替你还原窗口）。"
            )

    else:
        try:
            info = gui.get_window_info()

        except Exception as exc:                                   # noqa: BLE001
            return (
                f"没有可截图的 PLECS 窗口：{type(exc).__name__}: {exc}\n"
                "处理方式：把 PLECS 主窗口从最小化恢复后重试。\n"
                "（本工具只读观察，不会替你激活或还原窗口。）"
            )

        # V7.10 补漏：缺省分支此前**没有**最小化检查（只有 title_contains
        # 分支查了），于是不传 title_contains 时会去截一张最小化窗口的空图，
        # 白白浪费一次调用。这里把两条分支的检查对齐。
        if info.minimized:
            return (
                f"PLECS 窗口处于最小化状态，无法截图：{info.title!r}\n"
                "处理方式：把 PLECS 主窗口恢复显示后重试"
                "（本工具只读观察，不会替你激活或还原窗口）。\n"
                "提示：只想看整图布局的话不必截图，"
                "用 plecs_style_schematic / plecs_inspect_schematic 更快。"
            )

        if not info.visible:
            return (
                f"PLECS 窗口存在但不可见：{info.title!r}\n"
                "处理方式：让它显示出来（未激活也可以）再重试。"
            )

    # ---------- 目标文件名 ----------
    if file_name is None or not str(file_name).strip():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        base_name = f"plecs_{stamp}"

    else:
        raw_name = os.path.basename(str(file_name).strip())

        if not raw_name:
            return "参数无效：file_name 不能为空字符串。"

        # 只保留安全字符，避免路径穿越与非法文件名
        base_name = re.sub(r"[^A-Za-z0-9_\-\u4e00-\u9fff]", "_", raw_name)

        if base_name.lower().endswith(".png"):
            base_name = base_name[:-4]

    try:
        os.makedirs(GUI_DIR, exist_ok=True)

        target = os.path.join(GUI_DIR, base_name + ".png")
        attempt = 2

        while os.path.exists(target):
            target = os.path.join(GUI_DIR, f"{base_name}_{attempt}.png")
            attempt += 1

        image = gui.capture_window(output_path=target, hwnd=info.hwnd)

    except Exception as exc:                                       # noqa: BLE001
        return f"截图失败：{type(exc).__name__}: {exc}"

    width, height = image.size

    return (
        f"PLECS 窗口：标题={info.title!r}  PID={info.pid}\n"
        f"窗口位置：({info.left}, {info.top})  尺寸={info.width}x{info.height}"
        f"  可见={info.visible}  最小化={info.minimized}\n"
        f"截图已保存：{target}（图像 {width}x{height}）\n"
        "请用 read_files 读取该路径查看画面。\n"
        "\n"
        "【适用范围】截图是**像素级局部确认**手段，"
        "适合核对符号长什么样、端子朝哪边、标签有没有压线。\n"
        "PLECS 4.7 打开模型时视图恒为 1:1 且停在画布左上角，"
        "键盘/滚轮事件送不进 Qt 窗口，\n"
        "因此**不要用截图判断整图布局**（那需要多张图拼接，是最慢的一条路）。\n"
        "判断拓扑、坐标、宽高比、排距请改用：\n"
        "  plecs_inspect_schematic —— 元件清单 / 参数 / 坐标 / 电气连接\n"
        "  plecs_lint_schematic    —— 几何合法性（幽灵线 / 端子复用 / 斜线）\n"
        "  plecs_style_schematic   —— 外接框 / 宽高比 / 排距 / 空白带\n"
        "  results\\gui\\draw_layout.py —— 自绘布局图（可判断线是否压符号）"
    )


@mcp.tool()
def plecs_theory_pi(
    inductance_h: float,
    capacitance_f: float,
    load_resistance_ohm: float,
    series_resistance_ohm: float,
    v_in_v: float,
    f_sw_hz: float = 20000.0,
    fc_i_hz: float = 1000.0,
    fc_v_hz: float = 100.0,
    plant: str = "vin",
    v_out_v: float | None = None
) -> str:
    """
    按小信号公式直接算出两组 PI 初值（不依赖 PLECS、不跑仿真）。

    电流内环：kp_i = 2π·fc_i·L / V_drive，ki_i = kp_i·r / L
    电压外环：kp_v = 2π·fc_v·C，          ki_v = kp_v / (R·C)

    全部输入必须是 SI 单位（H、F、Ω、V、Hz），不接受 220µH 这类带词头的写法。

    inductance_h           ：电感 L（H）
    capacitance_f          ：母线电容 C（F）
    load_resistance_ohm    ：负载电阻 R（Ω）
    series_resistance_ohm  ：电感等效串联电阻 r（Ω，必须 > 0，否则 Ki 退化为 0）
    v_in_v                 ：输入电压 Vin（V）
    f_sw_hz                ：开关频率（Hz），用于带宽约束检查
    fc_i_hz / fc_v_hz      ：电流环 / 电压环设计穿越频率（Hz）
    plant                  ："vin"（buck/降压侧）或 "vout"（boost/升压侧）
    v_out_v                ：输出电压 Vout（V）；plant="vout" 时必填

    结果只是迭代起点：最终参数必须由真实仿真决定。
    """

    # ---------- 数值校验 ----------
    numeric_inputs = {
        "inductance_h": inductance_h,
        "capacitance_f": capacitance_f,
        "load_resistance_ohm": load_resistance_ohm,
        "series_resistance_ohm": series_resistance_ohm,
        "v_in_v": v_in_v,
        "f_sw_hz": f_sw_hz,
        "fc_i_hz": fc_i_hz,
        "fc_v_hz": fc_v_hz,
    }

    for name, value in numeric_inputs.items():
        try:
            number = float(value)

        except (TypeError, ValueError):
            return f"参数无效：{name} 必须是数值，收到 {value!r}"

        if not math.isfinite(number):
            return f"参数无效：{name} 必须是有限数值，收到 {value!r}"

    # ---------- 调用纯公式模块 ----------
    try:
        calculator = _import_agent_module("agent.optimizer.pi_calculator")

    except Exception as exc:
        return f"公式模块加载失败：{type(exc).__name__}: {exc}"

    try:
        circuit = calculator.CircuitParams(
            L_h=float(inductance_h),
            r_ohm=float(series_resistance_ohm),
            C_f=float(capacitance_f),
            R_ohm=float(load_resistance_ohm),
            v_in_v=float(v_in_v),
            f_sw_hz=float(f_sw_hz),
            v_out_v=None if v_out_v is None else float(v_out_v),
        )

        result = calculator.compute_pi(
            circuit,
            fc_i_hz=float(fc_i_hz),
            fc_v_hz=float(fc_v_hz),
            plant=plant,
        )

        report = calculator.render_result(result)

    except Exception as exc:
        return f"理论计算被拒绝：{type(exc).__name__}: {exc}"

    # ---------- 结论在前，完整推导在后 ----------
    head = [
        "PI 理论初值（小信号平均模型，仅作迭代起点）",
        f"  电流内环：kp_i = {result.kp_i:.6g}，ki_i = {result.ki_i:.6g}",
        f"  电压外环：kp_v = {result.kp_v:.6g}，ki_v = {result.ki_v:.6g}",
        f"  穿越频率：fc_i = {result.fc_i:g} Hz，fc_v = {result.fc_v:g} Hz",
        f"  电流环参考电压 V_drive = {result.drive_voltage_v:g} V"
        f"（plant={result.plant}）",
        "",
        "———— 推导与检查 ————",
    ]

    return "\n".join(head + list(report))


@mcp.tool()
def plecs_build_topology(
    template_model: str,
    output_file: str | None = None,
    vin_v: float = 50.0,
    inductance_h: float = 300e-6,
    capacitance_f: float = 1000e-6,
    load_resistance_ohm: float = 30.0,
    fsw_hz: float = 20000.0,
    duty: float = 0.5,
    add_ground: bool = True,
    add_measurement: bool = True,
    blank_canvas: bool = False,
    overwrite: bool = False
) -> str:
    """
    生成一张完整的开环 BUCK 电路图，写入新的 .plecs 文件（V5.2 拓扑生成）。

    元件模板、参数名、端子编号全部从真实 .plecs 模型里挖出来（扫描两个 PLECS
    安装目录下的 projects、examples、MODE、tsps），查不到证据就直接报错，
    绝不猜测——宁可拒绝生成，也不产出"看着成功、其实接错"的电路。

    **只写新文件**：模板模型只读，绝不会被改写；也不调用 plecs.set / save / simulate。
    生成后会重新解析文件做自证（元件、参数、坐标、电气网络、原模型内容保留情况）。

    template_model      ：画布模板 .plecs（只读）。想「打开即见」就传空白画布
                          D:\\PLECS_AGENT\\results\\TEST\\agent_test1.plecs
                          （0 元件 0 连线），新电路会落在左上角
    output_file         ：输出路径，缺省 results\\TEST\\buck_<时间戳>.plecs
    vin_v / inductance_h / capacitance_f / load_resistance_ohm：主电路参数（SI）
    fsw_hz / duty       ：开关频率与固定占空比（本工具生成开环电路，不做闭环）
    add_ground          ：是否放接地元件
    add_measurement     ：是否放电压表 + 顶层 Output（缺了它仿真采不到波形）
    blank_canvas        ：清空画布原有内容，输出模型只含新电路 —— 新电路落在
                          左上角，打开就能看到；为 False 时新电路排在原有内容
                          下方（保留原有电路，但打开后要滚动才看得到）。
                          画布**本来就没有元件**时会自动对齐视口，不必传 True
    overwrite           ：输出文件已存在时是否覆盖

    下一步通常接 plecs_inspect_schematic 复核，再用 plecs_open_model 载入 PLECS。

    实测状态（2026-11-06，PLECS 4.7）：
        **元件层与连线层都可用**——载入后无连接错误，`plecs.simulate` 能取到
        顶层 Output 的波形（24 V / duty 0.5 的样例收敛到 Vout ≈ 11.99 V）。
        为此生成器会在根级补 `Terminal { Type Output; Index "N" }` 声明：
        只放 Output 元件而不声明端口时，仿真会「成功」但返回空波形。
        另外实测 PLECS 打开模型时视图恒定位在画布左上角（改文件里的
        `Location` 或把元件挪到负坐标都不影响），所以想要「打开即见」就用
        blank_canvas=True。
    """

    try:
        builder = _import_agent_module("agent.plecs.topology_builder")

    except Exception as exc:
        return f"拓扑模块加载失败：{type(exc).__name__}: {exc}"

    # ---------- 模板模型 ----------
    try:
        template = _validate_plecs_path(template_model)

    except ValueError as exc:
        return f"参数无效：{exc}"

    # ---------- 数值校验 ----------
    numeric_inputs = {
        "vin_v": vin_v,
        "inductance_h": inductance_h,
        "capacitance_f": capacitance_f,
        "load_resistance_ohm": load_resistance_ohm,
        "fsw_hz": fsw_hz,
        "duty": duty,
    }

    for name, value in numeric_inputs.items():
        try:
            number = float(value)

        except (TypeError, ValueError):
            return f"参数无效：{name} 必须是数值，收到 {value!r}"

        if not math.isfinite(number) or number <= 0.0:
            return f"参数无效：{name} 必须是正的有限数值，收到 {value!r}"

    if not 0.0 < float(duty) < 1.0:
        return f"参数无效：duty 必须在 (0, 1) 之间，收到 {duty!r}"

    # ---------- 输出路径 ----------
    if output_file is None or not str(output_file).strip():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        target = os.path.join(TEST_DIR, f"buck_{stamp}.plecs")

    else:
        target = os.path.abspath(str(output_file).strip())

        if not target.lower().endswith(".plecs"):
            return "参数无效：output_file 必须以 .plecs 结尾"

    if os.path.abspath(target) == template:
        return "参数无效：output_file 不能是 template_model 本身（拒绝覆盖画布模板）"

    try:
        os.makedirs(os.path.dirname(target) or TEST_DIR, exist_ok=True)

    except OSError as exc:
        return f"创建输出目录失败：{exc}"

    # ---------- 生成 ----------
    try:
        result = builder.build_buck(
            template,
            target,
            float(vin_v),
            float(inductance_h),
            float(capacitance_f),
            float(load_resistance_ohm),
            float(fsw_hz),
            float(duty),
            add_ground=bool(add_ground),
            add_measurement=bool(add_measurement),
            blank_canvas=bool(blank_canvas),
            overwrite=bool(overwrite),
        )

    except Exception as exc:
        return f"拓扑生成失败：{type(exc).__name__}: {exc}"

    verdict = "自证全部通过" if result.ok() else "自证存在失败项（不建议使用）"

    return "\n".join([
        result.describe(),
        "",
        f"结论：{verdict}",
        f"输出文件：{result.output_path}",
        "下一步：plecs_open_model 载入 → plecs_simulate 取顶层 Output 波形"
        "（本模型的 Output 端口已在根级声明，能直接拿到曲线）。",
        "生成多个版本后，可用 plecs_cleanup(keep=[最终文件名]) 清理中间测试版本。",
    ])


CIRCUIT_DEFAULT_DIR = os.path.join(RESULTS_DIR, "TEST")
MAX_CIRCUIT_ITEMS = 400


def _circuit_output_path() -> str:
    """默认输出名：results/TEST/circuit_<时间戳>.plecs。"""

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    return os.path.join(CIRCUIT_DEFAULT_DIR, f"circuit_{stamp}.plecs")


def _normalize_circuit_items(value, label: str) -> list:
    """parts / links 归一化成列表：接受数组、单个对象、分号分隔字符串。"""

    if value is None:
        return []

    if isinstance(value, str):
        text = value.strip()

        if not text:
            return []

        return [item.strip() for item in text.split(";") if item.strip()]

    if isinstance(value, dict):
        return [value]

    if isinstance(value, (list, tuple)):
        return list(value)

    raise ValueError(
        f"{label} 必须是数组（或分号分隔的字符串），收到 {type(value).__name__}")


@mcp.tool()
def plecs_build_circuit(
    template_model: str,
    parts: list,
    links: list | None = None,
    output_file: str | None = None,
    wire_type: str = "Wire",
    blank_canvas: bool = False,
    auto_layout: bool = True,
    overwrite: bool = False,
    verify: bool = True,
    template_models: list | None = None
) -> str:
    """
    通用电路搭建：把「元件清单 + 连接表」写成一张新的 .plecs 电路（V7.5）。

    与 plecs_build_topology（专用 BUCK 生成器）互补：本工具不知道任何拓扑，
    拓扑由你用 parts + links 直接描述，它只负责**校验有没有证据 → 写进去 →
    再读出来核对**。

    **只写新文件**：模板模型只读（写完逐字节比对未被改动），
    不调用 plecs.set / plecs.save / plecs.simulate。

    template_model：画布模板 .plecs（只读）。提供模型结构、根设置与元件模板。
                    想要「打开即见」就传空白画布
                    D:\\PLECS_AGENT\\results\\TEST\\agent_test1.plecs
    parts         ：元件清单，每项支持三种写法
                    * {"type": "Resistor", "name": "R1", "x": 100, "y": 200,
                       "rotation": 0, "flipped": "off", "parameters": {"R": "10"}}
                    * "Resistor:R1:100:200"（第 5 段可选 rotation）
                    * 省略 x/y 时由 auto_layout 自动排网格
                    可选 "role": series/shunt/load/bus/measure/ground/leg：
                    省略 rotation/flipped 时，按 `agent/plecs/power_layout.py`
                    的功率级规范自动补齐（横向 L/R 用 left、母线源 + 朝上、
                    电压表 up、GND up 等），避免线穿器件。
    links         ：连接表，每项支持三种写法
                    * {"a": "L1", "pa": 2, "b": "C1", "pb": 1}（也接受
                      component_a/port_a/component_b/port_b）
                    * "L1:2-C1:1"
                    * 网络式 {"net": "VOUT", "terminals": [["L1", 2], ["C1", 1],
                      ["R1", 1]]} —— 第一个端子作根、其余自动写成 Branch
    wire_type     ：links 的缺省连线类型，"Wire"（电气）/ "Signal"（信号）
    blank_canvas  ：清空画布原有内容，输出只含本次新电路（打开即在左上角）
    auto_layout   ：给缺坐标的元件自动排网格（间距 300/200，避开已有元件）
    overwrite     ：输出文件已存在时是否覆盖
    verify        ：自证不符时是否报错并删除输出（默认 True）
    template_models：额外的模板模型路径列表（缺省扫描两个 PLECS 安装目录下的真实模型）

    **端子号必须有证据**：每个 (元件类型, 端子号) 都要在同类型元件的真实连线里
    出现过，否则直接报错并列出可用端子——不会按「1=正 2=负」去猜。
    **一个端子只能属于一条 Connection**：同一端子被两条连线引用时直接报错，
    并提示改用网络式写法（否则 PLECS 载入时报 Cannot create connection）。
    """

    try:
        builder = _import_agent_module("agent.plecs.circuit_builder")
        layout_mod = _import_agent_module("agent.plecs.power_layout")

    except Exception as exc:
        return f"电路搭建模块加载失败：{type(exc).__name__}: {exc}"

    # ---------- 模板模型 ----------
    try:
        template = _validate_plecs_path(template_model)

    except ValueError as exc:
        return f"参数无效：{exc}"

    # ---------- 元件 / 连线 ----------
    try:
        part_items = _normalize_circuit_items(parts, "parts")
        link_items = _normalize_circuit_items(links, "links")

    except ValueError as exc:
        return f"参数无效：{exc}"

    # V8.5：先按功率级规范补齐未显式给出的朝向（L/R 用 left、母线源 + 朝上、
    # 电压表 up、GND up 等），再进入布局与布线——不要边摆边连。
    try:
        layout_mod.apply_orientation(part_items)

    except Exception:
        pass        # 规范补全失败不阻断生成，下面还会做布局检查

    if not part_items:
        return "参数无效：parts 至少要给一个元件"

    for label, items in (("parts", part_items), ("links", link_items)):
        if len(items) > MAX_CIRCUIT_ITEMS:
            return (f"参数无效：{label} 有 {len(items)} 项，"
                    f"超过单次上限 {MAX_CIRCUIT_ITEMS}")

    models = None

    if template_models:
        try:
            models = [_validate_plecs_path(str(item))
                      for item in _normalize_circuit_items(template_models,
                                                           "template_models")]

        except ValueError as exc:
            return f"参数无效：template_models 里的 {exc}"

    # ---------- 输出路径 ----------
    if output_file is None or not str(output_file).strip():
        target = _circuit_output_path()

    else:
        target = os.path.abspath(str(output_file).strip())

        if not target.lower().endswith(".plecs"):
            return "参数无效：output_file 必须以 .plecs 结尾"

    if os.path.abspath(target) == template:
        return "参数无效：output_file 不能是 template_model 本身（拒绝覆盖画布模板）"

    try:
        os.makedirs(os.path.dirname(target) or CIRCUIT_DEFAULT_DIR,
                    exist_ok=True)

    except OSError as exc:
        return f"创建输出目录失败：{exc}"

    # ---------- 生成 ----------
    try:
        result = builder.build_circuit(
            template, target, part_items, link_items,
            wire_type=str(wire_type or "Wire"),
            overwrite=bool(overwrite), blank_canvas=bool(blank_canvas),
            verify=bool(verify), template_models=models or (),
            auto_layout=bool(auto_layout),
        )

    except Exception as exc:
        return (f"电路生成失败（未留下不完整的输出文件）："
                f"{type(exc).__name__}: {exc}")

    if result.ok():
        verdict = "自证全部通过"
    elif verify:
        verdict = "自证存在失败项（本应已报错，请检查）"
    else:
        verdict = "自证存在失败项（verify=False，文件已保留，未确认可用）"

    try:
        layout_report = layout_mod.format_findings(
            layout_mod.validate_layout(result.output_path))

    except Exception as exc:                                   # noqa: BLE001
        layout_report = (f"布局规范检查失败：{type(exc).__name__}: {exc}")

    return "\n".join([
        result.describe(),
        "",
        f"结论：{verdict}",
        f"输出文件：{result.output_path}",
        layout_report,
        "下一步：plecs_inspect_schematic 复核 → plecs_open_model 载入 → "
        "plecs_simulate 取波形（顶层 Output 端口已自动在根级声明）。",
        "生成多个版本后，可用 plecs_cleanup(keep=[最终文件名]) 清理中间测试版本。",
    ])


@mcp.tool()
def plecs_power_layout_check(model_file: str) -> str:
    """
    按功率级布局规范检查一张 .plecs（V8.5）。

    检查四类问题：
      1. 朝向/极性：母线源 + 是否朝上、横向 L/R 是否误用 right、GND/电压表方向；
      2. 折点是否落在元件符号框内（“线从器件中间穿过”的根因）；
      3. 是否存在斜线段；
      4. 线段是否穿过其它元件本体。

    规范与「为什么这样画」的说明收录在 `agent/plecs/power_layout.py` 顶部。
    """

    try:
        path = _validate_plecs_path(model_file)

    except ValueError as exc:
        return f"参数无效：{exc}"

    try:
        layout_mod = _import_agent_module("agent.plecs.power_layout")
        findings = layout_mod.validate_layout(path)
        report = layout_mod.format_findings(findings)
        rules = layout_mod.describe_rules()

    except Exception as exc:                                   # noqa: BLE001
        return f"布局检查失败：{type(exc).__name__}: {exc}"

    return "\n".join([
        f"文件：{path}",
        report,
        "",
        rules,
    ])


def _normalize_connection_specs(value) -> list:
    """连线请求归一化成 dict 列表。

    接受三种写法：
      * dict：{component_a/port_a/component_b/port_b, waypoints?, branches?, wire_type?}
        （也接受简写 a/pa/b/pb）
      * 字符串 "L1:2 - C1:1"（不支持折点，折点请用 dict）
      * 分号分隔的上述字符串
    """

    items = _normalize_circuit_items(value, "connections")
    specs = []

    for index, item in enumerate(items, start=1):
        if isinstance(item, dict):
            data = dict(item)

            for short, full in (("a", "component_a"), ("pa", "port_a"),
                                ("b", "component_b"), ("pb", "port_b")):
                if full not in data and short in data:
                    data[full] = data[short]

            for key in ("component_a", "port_a", "component_b", "port_b"):
                if key not in data:
                    raise ValueError(
                        f"第 {index} 条连线缺少字段 {key}：{item!r}")

            specs.append(data)
            continue

        if isinstance(item, str):
            text = item.strip()
            match = re.fullmatch(r"([^:\s]+):(\d+)\s*-\s*([^:\s]+):(\d+)",
                                 text)

            if not match:
                raise ValueError(
                    f"第 {index} 条连线 {text!r} 不是 A:1-B:2 写法；"
                    "要带折点或分支请改用 dict")

            specs.append({
                "component_a": match.group(1), "port_a": int(match.group(2)),
                "component_b": match.group(3), "port_b": int(match.group(4)),
            })
            continue

        raise ValueError(f"第 {index} 条连线的类型不认识：{type(item).__name__}")

    return specs


@mcp.tool()
def plecs_connect(
    model_file: str,
    connections: list,
    output_file: str | None = None,
    wire_type: str = "Wire",
    overwrite: bool = False,
    allow_existing: bool = False,
    strict_terminals: bool = False
) -> str:
    """
    在 model_path 的**副本**里批量写入真实 Connection（V5.1 布线器对外开口）。

    与 plecs_build_circuit 的区别：那个是「无 → 有」建整张电路；这个是给**已有**
    电路补/改连线，一次写入多条，任何一条不合法就整体不写。

    connections：每条支持
      * {"component_a": "L1", "port_a": 2, "component_b": "C1", "port_b": 1,
         "waypoints": [[735, 145], [735, 95]],
         "branches": [["R1", 1, [[735, 145]]]]}
      * "L1:2-C1:1"（不支持折点）
    wire_type      ：Wire（电气）/ Signal（控制信号）
    output_file    ：输出路径，缺省 <stem>_wired.plecs；**绝不写回 model_file**
    allow_existing ：已存在同一端子对时是否允许重复连
    strict_terminals：端子号无法从模型确认时是否直接拒绝（缺省放行并标注）

    写盘后会自动回读核对；**不调用 plecs.set / save / simulate**。
    **一个端子只能出现在一条 Connection 里**，多路请用 branches。
    """

    try:
        path = _validate_plecs_path(model_file)

    except ValueError as exc:
        return f"参数无效：{exc}"

    try:
        specs = _normalize_connection_specs(connections)

    except ValueError as exc:
        return f"参数无效：{exc}"

    if not specs:
        return "参数无效：connections 至少要给一条"

    if len(specs) > MAX_CIRCUIT_ITEMS:
        return (f"参数无效：connections 有 {len(specs)} 条，"
                f"超过单次上限 {MAX_CIRCUIT_ITEMS}")

    target = None

    if output_file and str(output_file).strip():
        target = os.path.abspath(str(output_file).strip())

        if not target.lower().endswith(".plecs"):
            return "参数无效：output_file 必须以 .plecs 结尾"

        if target == path:
            return "参数无效：output_file 不能是 model_file 本身（拒绝覆盖源模型）"

    try:
        wirer = _import_agent_module("agent.plecs.component_wirer")
        wires = wirer.connect_components_batch(
            path, specs, output_path=target, overwrite=bool(overwrite),
            wire_type=str(wire_type or "Wire"),
            allow_existing=bool(allow_existing),
            strict_terminals=bool(strict_terminals))

    except Exception as exc:
        return f"连线失败（未写入任何内容）：{type(exc).__name__}: {exc}"

    lines = ["写入 %d 条连线。" % len(wires)]

    for wire in wires:
        lines.append("  " + wire.describe())

        for note in wire.notes:
            if note and ("无法" in note or "缺" in note):
                lines.append("      注意：" + note)

    lines.append("")
    lines.append(f"输出文件：{wires[0].output_path}")
    lines.append("下一步：plecs_lint_schematic 查几何（R1 幽灵线 / R3 端子重复），"
                 "再用 plecs_open_model 载入。")

    return "\n".join(lines)


@mcp.tool()
def plecs_cleanup(
    directory: str | None = None,
    keep: list | None = None,
    confirm: bool = False,
    pattern: str = "auto"
) -> str:
    """
    清理生成过程中留下的中间/测试版本文件，只保留最终交付文件（V8.3）。

    典型用法：生成最终电路后调用一次，keep 写最终文件名（或相对路径），
    工具会删掉同目录下明显是「中间/测试版本」的 .plecs 与临时数据。

    directory ：清理目录，缺省 results\\TEST。只允许落在本项目 results\\ 内。
    keep      ：要保留的文件名或相对路径（相对 directory）；这些永不删除。
    confirm   ：默认 False = 只列出将要删除的文件，不真删；True 才执行删除。
    pattern   ："auto"（默认）按后缀/目录名识别中间文件；
                "versions" 只删带版本号后缀的（*_v2、*_v16 …）；
                "all" 删除目录下除 keep 外的全部文件（慎用）。

    识别为「中间/测试」的规则（pattern=auto）：
      - 位于 _tmp / _superseded 子目录内；
      - 文件名以 probe_ / tmp_ / _ 开头；
      - 文件名匹配 *_v<N>、*_test / *_copy / *_backup / *_draft / *_old；
      - 扩展名为 .npz / .bak 的临时数据。

    安全保证：只删普通文件、不删目录、不跟随符号链接；路径规范化后必须落在
    本项目 results 内，否则拒绝；keep 里列出的路径一律保护；返回逐文件清单。
    """

    root = (os.path.abspath(str(directory).strip())
            if directory and str(directory).strip() else TEST_DIR)
    results_root = os.path.abspath(RESULTS_DIR)

    if not (root == results_root
            or root.startswith(results_root + os.sep)):
        return (f"参数无效：directory 必须落在本项目 results 目录内"
                f"（{results_root}），收到 {root}")

    if not os.path.isdir(root):
        return f"目录不存在：{root}"

    keep_set: set = set()

    try:
        keep_items = _normalize_circuit_items(keep, "keep")

    except ValueError as exc:
        return f"参数无效：{exc}"

    for item in keep_items:
        text = str(item)

        if os.path.isabs(text):
            keep_set.add(os.path.normcase(os.path.abspath(text)))
        else:
            keep_set.add(
                os.path.normcase(os.path.abspath(os.path.join(root, text))))

    pattern = str(pattern or "auto").strip().lower()

    if pattern not in ("auto", "versions", "all"):
        return "参数无效：pattern 只支持 auto / versions / all，收到 %r" % pattern

    def is_intermediate(rel: str, name: str, ext: str) -> bool:
        if pattern == "all":
            return True

        parts = rel.replace("\\", "/").split("/")

        if any(part in ("_tmp", "_superseded") for part in parts):
            return True

        lower = name.lower()

        if pattern == "versions":
            return bool(re.search(r"_v\d+", lower)) and ext in (".plecs",)

        if ext in (".npz", ".bak"):
            return True

        if lower.startswith(("probe_", "tmp_", "_")):
            return True

        if re.search(r"_v\d+", lower):
            return True

        return any(marker in lower
                   for marker in ("_test", "_copy", "_backup",
                                  "_draft", "_old"))

    candidates = []
    protected = 0

    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root)

            if os.path.normcase(os.path.abspath(full)) in keep_set:
                protected += 1
                continue

            ext = os.path.splitext(name)[1].lower()

            if is_intermediate(rel, name, ext):
                candidates.append(full)

    lines = [f"目录：{root}"]

    if not candidates:
        lines.append("没有需要清理的中间文件（目录干净，或全部被 keep 保护）。")
        return "\n".join(lines)

    lines.append(f"待清理 {len(candidates)} 个中间文件：")

    for full in sorted(candidates):
        lines.append("  - %s" % os.path.relpath(full, root))

    lines.append(f"被 keep 保护（不删）：{protected} 个")

    if not confirm:
        lines.append("")
        lines.append("本次为预览（dry-run），未删除任何文件。"
                     "确认清单无误后传 confirm=True 执行。")
        return "\n".join(lines)

    deleted = 0
    failed = 0

    for full in candidates:
        try:
            if os.path.islink(full):
                failed += 1
                lines.append(f"  跳过（符号链接，不删）："
                             f"{os.path.relpath(full, root)}")
                continue

            os.remove(full)
            deleted += 1

        except OSError as exc:
            failed += 1
            lines.append(f"  删除失败：{os.path.relpath(full, root)}（{exc}）")

    lines.append("")
    lines.append(f"删除完成：成功 {deleted} 个，失败 {failed} 个。")

    return "\n".join(lines)


@mcp.tool()
def plecs_open_model(model_file: str, confirm_open: bool = False) -> str:
    """
    用 RPC plecs.load 把指定 .plecs 文件载入 PLECS，并回读根参数确认加载成功。

    安全语义：
    - **同一文件已在内存时先 close 再 load**：PLECS 对已打开的路径再 load 只会
      把窗口提到前面，**不会重读磁盘**，于是「改完文件再载入」看到的还是旧电路。
      因此若 statistics 里查到同路径模型，本工具先 plecs.close 它，让磁盘成为
      唯一来源。副作用：该模型未保存的修改会丢——所以下面仍保留标题检查。
    - 若检测到 PLECS 窗口标题带 `*`（有未保存修改），
      默认**拒绝执行**，必须在确认无风险后显式传 confirm_open=True。

    model_file   ：要载入的 .plecs 绝对路径
    confirm_open ：确认可以载入（当前模型有未保存修改时必须显式给出）

    载入后模型名取文件名主干（不含 .plecs），可用它拼元件路径给 get_component。
    """

    try:
        path = _validate_plecs_path(model_file)

    except ValueError as exc:
        return f"参数无效：{exc}"

    model_name = os.path.splitext(os.path.basename(path))[0]

    # ---------- 未保存修改检测（只读观察窗口标题） ----------
    title = ""
    title_known = False

    try:
        gui = _import_agent_module("agent.plecs.gui_session")
        info = gui.get_window_info()
        title = info.title or ""
        title_known = True

    except Exception:                                              # noqa: BLE001
        # 读不到窗口信息（典型情况：主窗口被最小化）。
        # 此时**无法证明**当前模型已保存，因此不能默认放行。
        title = ""

    if not confirm_open:
        if not title_known:
            return (
                "无法读取 PLECS 窗口标题，因此不能确认当前模型是否已保存。\n"
                "为避免冲掉未保存的工作，本工具默认不执行 load。\n"
                "处理方式（任选其一）：\n"
                "  1. 把 PLECS 主窗口从最小化恢复后重试（本工具就能读到标题）；\n"
                "  2. 确认当前模型已保存或可以丢弃后，显式传 confirm_open=True。"
            )

        if "*" in title:
            return (
                f"检测到 PLECS 当前模型有未保存修改：窗口标题={title!r}\n"
                "本工具会调用 plecs.load 载入新模型；若你的 PLECS 只支持单文档窗口，\n"
                "当前未保存的内容可能被替换掉。\n"
                "请先在 PLECS 里按 Ctrl+S 保存，"
                "或确认无风险后传 confirm_open=True 重试。"
            )

    # ---------- 已在内存的同一文件：先 close，否则 load 只激活窗口、不重读 ----------
    # 实测（PLECS 4.7）：对**同一路径**再次 plecs.load 时，PLECS 只把已有窗口提到
    # 前面，磁盘上的新内容不会被读进来——于是「改完文件再截图」看到的还是旧电路。
    # 所以这里先查 statistics，若同路径模型已打开就先 close 再 load，让磁盘成为唯一来源。
    steps = []
    reopened = None

    try:
        entries, _ = _rpc_model_entries()

    except Exception:                                              # noqa: BLE001
        entries = []

    for entry in entries:
        filename = entry.get("filename") or ""

        if not filename:
            continue

        try:
            same = (os.path.normcase(os.path.abspath(filename))
                    == os.path.normcase(os.path.abspath(path)))

        except Exception:                                          # noqa: BLE001
            same = False

        if same:
            reopened = entry.get("id") or model_name
            break

    if reopened:
        try:
            rc = proxy.plecs.close(reopened)
            steps.append(
                f"检测到 {reopened} 已在内存，先 plecs.close 返回 {rc!r}"
                "（否则 load 只激活窗口、不重读文件）"
            )

        except Exception as exc:                                   # noqa: BLE001
            steps.append(
                f"plecs.close({reopened}) 失败：{type(exc).__name__}: {exc}"
                "（继续尝试 load）"
            )

    try:
        rc = proxy.plecs.load(path)
        steps.append(f"plecs.load({os.path.basename(path)}) 返回 {rc!r}")

    except xmlrpc.client.Fault as exc:
        return (
            f"载入失败（PLECS 返回错误）：{exc.faultString}\n"
            f"路径：{path}"
        )

    except Exception as exc:                                       # noqa: BLE001
        return f"载入失败：{type(exc).__name__}: {exc}\n路径：{path}"

    # ---------- 回读校验 ----------
    try:
        root = proxy.plecs.get(model_name)

    except Exception as exc:                                       # noqa: BLE001
        return (
            "文件已提交给 plecs.load，但按模型名读不到根参数：\n"
            + "\n".join(steps)
            + f"\n尝试的模型名：{model_name}\n"
            f"错误：{type(exc).__name__}: {exc}\n"
            "可能原因：模型名与文件名不一致。请用 plecs_screenshot 确认画面。"
        )

    params = {}

    if isinstance(root, (list, tuple)):
        for item in root:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                params[item[0]] = item[1]

    return "\n".join(steps + [
        f"模型名：{model_name}（元件路径写法：{model_name}/元件名）",
        f"TimeSpan：{params.get('TimeSpan')}  MaxStep：{params.get('MaxStep')}",
        "下一步：simulate_model 跑仿真，或 plecs_screenshot 看电路图。",
    ])


# ==================================================
# 4.2.1 模型清单与状态（V7.4：用 plecs.statistics 取代“猜文件在哪”）
# ==================================================

def _sorted_model_files() -> list[str]:
    """扫已知目录里的 .plecs（只列一层子目录），供 RPC 不可用时降级使用。"""

    found = []

    for root in MODEL_SEARCH_ROOTS:

        if not os.path.isdir(root):
            continue

        try:
            entries = sorted(os.listdir(root))

        except OSError:
            continue

        for entry in entries:

            path = os.path.join(root, entry)

            if os.path.isfile(path) and path.lower().endswith(".plecs"):
                found.append(path)
                continue

            if not os.path.isdir(path):
                continue

            try:
                nested = sorted(os.listdir(path))

            except OSError:
                continue

            for inner in nested:

                inner_path = os.path.join(path, inner)

                if inner_path.lower().endswith(".plecs") and os.path.isfile(inner_path):
                    found.append(inner_path)

    return found


def _format_model_status_from_rpc(entries: list[dict],
                                  model_name: str | None) -> str:
    """RPC 可用时的模型清单；给了 model_name 就额外给通道语义。"""

    want = (model_name or "").strip()

    if want:

        chosen = [entry for entry in entries if entry["id"] == want]

        if not chosen:
            ids = "、".join(entry["id"] for entry in entries[:20])
            return (
                f"PLECS 里没有名为 {want} 的模型。\n"
                f"当前已打开的模型（{len(entries)} 个）：{ids}\n"
                f"提示：模型名就是文件名主干（不含 .plecs），"
                f"例如 {entries[0]['id']} 这种写法。"
            )

    else:
        chosen = entries

    libraries = sum(1 for entry in entries if entry["library"])

    lines = [
        f"PLECS 侧共 {len(entries)} 个模型（其中库模型 {libraries} 个）",
        "",
    ]

    missing = 0

    for entry in chosen:

        filename = entry["filename"]

        if filename and os.path.isfile(filename):
            file_mark = "✓"
            shown_path = os.path.abspath(filename)

        elif filename:
            file_mark = "✗"
            missing += 1
            shown_path = f"{os.path.abspath(filename)}（文件不存在）"

        else:
            file_mark = "?"
            shown_path = "（PLECS 未给出文件路径）"

        kind = "库" if entry["library"] else "模型"
        lines.append(
            f"  {file_mark} {entry['id']}  [{kind}]  state={entry['state']}  {shown_path}"
        )

    if not want:
        lines.append("")
        lines.append(
            f"文件存在性：{len(chosen) - missing}/{len(chosen)} 个路径可读"
        )
        lines.append(
            "提示：模型名取上面每行第一个字段，可直接用于 "
            "simulate_model(model_name=...)。"
            "要看某个模型的通道语义，传 model_name 单独查一次。"
        )
        return "\n".join(lines)

    return _format_single_model_status(chosen[0])


def _format_single_model_status(entry: dict) -> str:
    """单个模型的详情：状态 + 文件 + 顶层输出通道语义。"""

    described = describe_output_channels(entry["id"], entry["filename"])

    lines = [
        f"模型：{entry['id']}",
        f"状态：state={entry['state']}，库模型：{'是' if entry['library'] else '否'}",
        f"文件：{entry['filename'] or '（PLECS 未给出）'}",
        "",
    ]

    if described["ok"]:

        channels = described["channels"]
        lines.append(f"顶层输出通道：{len(channels)} 个")

        for meta in channels:

            index = meta.get("index")
            text = describe_channel_text(channels, index if isinstance(index, int) else 0)
            lines.append(
                "  通道 %s（%s）← Output 元件 %s（Index=%s）"
                % ((index + 1) if isinstance(index, int) else "?",
                   text, meta.get("component"), meta.get("port"))
            )

    else:
        lines.append("顶层输出通道：无法确定（见下方说明）")

    for note in described.get("notes") or []:
        lines.append(f"说明：{note}")

    lines.append("")
    lines.append(
        "下一步：simulate_model(model_name=\"%s\")；"
        "要核对电路用 plecs_screenshot 或 plecs_inspect_schematic。" % entry["id"]
    )

    return "\n".join(lines)


def _format_model_status_from_disk(error: str, model_name: str | None) -> str:
    """RPC 不可用时的降级输出：列出磁盘上的 .plecs，并写明降级原因。"""

    files = _sorted_model_files()
    want = (model_name or "").strip()
    shown = [path for path in files
             if not want or os.path.splitext(os.path.basename(path))[0] == want]

    lines = [
        "PLECS 侧状态不可用，已降级为磁盘扫描。",
        f"原因：{error or '未知'}",
        "",
    ]

    if shown:

        lines.append(f"磁盘上的模型文件（{len(shown)} 个）：")

        for path in shown[:40]:
            lines.append(f"  - {path}")

        if len(shown) > 40:
            lines.append(f"  … 其余 {len(shown) - 40} 个已省略")

        lines.append("")
        lines.append(
            "注意：这些是**文件**，不代表 PLECS 已载入；"
            "要让 PLECS 打开它，用 plecs_open_model(model_file=...)。"
        )

    else:
        lines.append(
            f"已知目录里没有找到 {want or '任何'} .plecs 文件"
            f"（搜索根：{'；'.join(MODEL_SEARCH_ROOTS)}）。"
        )

    return "\n".join(lines)


@mcp.tool()
def plecs_model_status(model_name: str | None = None) -> str:
    """
    列出 PLECS 当前打开的模型（名称、状态、文件路径），可选查单个模型的通道语义。

    数据只来自 RPC `plecs.statistics()`（只读，不载入、不仿真、不改参数）：

    - id       ：模型名，就是 simulate_model(model_name=...) 用的那个名字；
    - state    ：PLECS 报的模型状态（实测 idle 表示空闲；
                 其他取值本工具**原样显示，不做猜测**）；
    - filename ：PLECS 认为该模型对应的文件路径，比扫目录权威。

    model_name：
      * 不给 → 列出全部模型（不含通道语义，避免每次解析十几个 .plecs）；
      * 给出 → 只显示该模型，并额外解析它的顶层输出通道语义。

    PLECS 没启动或该版本不支持 statistics 时，本工具**降级为磁盘扫描**，
    并明确写出降级原因 —— 不会把“文件存在”说成“模型已载入”。
    """

    if model_name is not None and not isinstance(model_name, str):
        return "参数无效：model_name 必须是字符串（模型名或 None）。"

    entries, error = _rpc_model_entries()

    if entries:
        return _format_model_status_from_rpc(entries, model_name)

    return _format_model_status_from_disk(error, model_name)


# ==================================================
# 4.2.2 参数落盘（V7.4：RPC 没有 save，这是唯一能把改好的参数存下来的路）
# ==================================================

# 参数落盘的默认输出目录：与拓扑生成器一致，不往用户的模型目录里写东西
PATCH_DEFAULT_DIR = os.path.join(RESULTS_DIR, "TEST")


def _patch_output_path(source_path: str) -> str:
    """默认输出名：<源文件名>_patched_<时间戳>.plecs，落在 results/TEST。"""

    stem = os.path.splitext(os.path.basename(source_path))[0]
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    return os.path.join(PATCH_DEFAULT_DIR, f"{stem}_patched_{stamp}.plecs")


def _normalize_patch_changes(changes) -> tuple[dict[str, dict[str, str]], str]:
    """校验并规范化 changes，返回 ({元件名: {参数名: 新值文本}}, 问题描述)。

    全部输入在写盘之前一次性校验完：任一项不合法就整体不写，
    不会出现“改了一半”的文件。
    """

    if not isinstance(changes, dict) or not changes:
        return {}, 'changes 必须是非空字典，形如 {"R1": {"R": "30"}}'

    normalized: dict[str, dict[str, str]] = {}

    for component, params in changes.items():

        if not isinstance(component, str) or not component.strip():
            return {}, f"元件名必须是非空字符串，收到：{component!r}"

        name = component.strip()

        # 只拦真正的路径分隔符：`\n`（字面反斜杠 + n）是元件名里换行的合法写法，
        # 不能因为看到反斜杠就把 PID 这类名字拒掉。
        if "/" in name or re.search(r"\\(?!n)", name):
            return {}, (
                f"元件名不要带模型前缀或路径分隔符：{name!r}；"
                f'这里只要元件名本身，例如 "R1"。'
            )

        if name in normalized:
            return {}, f"元件名重复：{name}"

        if not isinstance(params, dict) or not params:
            return {}, f"{name} 的参数必须是 {{参数名: 新值}} 形式，且不能为空。"

        values = {}

        for variable, value in params.items():

            if not isinstance(variable, str) or not variable.strip():
                return {}, f"{name} 的参数名必须是非空字符串，收到：{variable!r}"

            if isinstance(value, bool):
                text = "true" if value else "false"

            elif isinstance(value, (int, float)):

                if isinstance(value, float) and not math.isfinite(value):
                    return {}, f"{name}/{variable} 的新值不是有限数：{value}"

                text = str(value)

            elif isinstance(value, str):
                text = value.strip()

            else:
                return {}, (
                    f"{name}/{variable} 的新值必须是数值或字符串，"
                    f"收到：{type(value).__name__}"
                )

            if not text:
                return {}, f"{name}/{variable} 的新值不能为空。"

            if "\n" in text or "\r" in text:
                return {}, f"{name}/{variable} 的新值不能含换行（会破坏 .plecs 结构）。"

            values[variable.strip()] = text

        normalized[name] = values

    return normalized, ""


def _match_component_name(by_name: dict, wanted: str) -> str | None:
    """在 by_name 里找元件名，兼容「真实换行」与「字面 \\n」两种写法。

    .plecs 文件把元件名里的换行存成 `\\n` 两个字符（如
    `Continuous PID\\nController1`），而 XML-RPC 返回的元件名是**真实换行**。
    用户/模型从两边抄来的名字写法不同，但指的是同一个元件，因此两种都认。
    """

    if not wanted:
        return None

    if wanted in by_name:
        return wanted

    for candidate in (wanted.replace("\n", "\\n"), wanted.replace("\\n", "\n")):
        if candidate in by_name:
            return candidate

    return None


def _verify_patched_model(origin_lines: list[str], output: str, document,
                          plans: list[dict],
                          touched: list[tuple[int, int]]) -> tuple[list[str], list[str]]:
    """重新解析写出的文件并逐项对账；返回 (通过的检查项, 问题列表)。

    这一层刻意做得“笨”：只比文本与回读值，不信任任何封装，
    以免生成器的便利接口把真实的写盘错误掩盖掉。

    origin_lines 必须是**打补丁之前**的原文（document.lines 会被原地改写，
    拿它做 diff 会永远得到“0 行变化”这种假结论）。
    """

    checks: list[str] = []
    problems: list[str] = []

    placer = _import_agent_module("agent.plecs.component_placer")

    try:
        reloaded = placer.PlecsDocument.load(output)

    except Exception as exc:                                       # noqa: BLE001
        return checks, [f"重新解析输出文件失败：{type(exc).__name__}: {exc}"]

    # ---- 元件数量 ----
    if len(reloaded.components) == len(document.components):
        checks.append(f"元件数 {len(reloaded.components)} 与源文件一致")
    else:
        problems.append("元件数不一致：源 %d，新 %d"
                        % (len(document.components), len(reloaded.components)))

    # ---- 根级 Name（base64 编码）逐字节相同 ----
    try:
        source_name = document.lines[document.name_line_index()]
        output_name = reloaded.lines[reloaded.name_line_index()]

        if source_name == output_name:
            checks.append("根级 Name（base64）逐字节相同，模型名未变")
        else:
            problems.append("根级 Name 行被改动：%r → %r"
                            % (source_name, output_name))

    except Exception as exc:                                       # noqa: BLE001
        problems.append(f"无法比较根级 Name 行：{exc}")

    # ---- 连线数量 ----
    if len(reloaded.connections) == len(document.connections):
        checks.append(f"连线数 {len(reloaded.connections)} 与源文件一致")
    else:
        problems.append("连线数不一致：源 %d，新 %d"
                        % (len(document.connections), len(reloaded.connections)))

    # ---- 参数：只有目标参数允许变化 ----
    expected = {(plan["block_name"], plan["variable"]): plan["new"]
                for plan in plans}
    param_problems = 0

    for before, after in zip(document.components, reloaded.components):

        if before.name != after.name or before.component_type != after.component_type:
            problems.append("元件身份变化：%s(%s) → %s(%s)"
                            % (before.name, before.component_type,
                               after.name, after.component_type))
            continue

        after_params = after.parameters_dict()

        for variable, old_value in before.parameters:

            want = expected.get((before.name, variable), old_value)
            actual = after_params.get(variable)

            if actual is None or not _parameter_values_equal(str(want), str(actual)):
                param_problems += 1
                problems.append("%s/%s 期望 %r，回读 %r"
                                % (before.name, variable, want, actual))

    if param_problems == 0:
        checks.append("全部 %d 个参数回读一致（含本次 %d 处改动）"
                      % (sum(len(block.parameters) for block in reloaded.components),
                         len(plans)))

    # ---- 行级 diff：变化必须落在被修改的元件块内 ----
    if len(origin_lines) != len(reloaded.lines):
        problems.append("行数变化：源 %d，新 %d（打补丁只应改值，不应增删行）"
                        % (len(origin_lines), len(reloaded.lines)))

    else:
        changed = [index for index, (a, b)
                   in enumerate(zip(origin_lines, reloaded.lines)) if a != b]
        outside = [index for index in changed
                   if not any(start <= index <= stop for start, stop in touched)]

        if outside:
            problems.append("有 %d 行改动落在目标元件块之外（行号：%s）"
                            % (len(outside),
                               ", ".join(str(index + 1) for index in outside[:10])))
        else:
            checks.append(
                "变化 %d 行，全部落在被修改的元件块内（%s）"
                % (len(changed),
                   ", ".join("第 %d 行" % (index + 1) for index in changed[:10]) or "无")
            )

        # 每个“值真的有变”的目标，必须在自己的块内留下改动痕迹
        for plan in plans:

            if str(plan["old"]) == str(plan["new"]):
                continue

            block = plan["block"]

            if not any(block.start_line <= index <= block.end_line
                       for index in changed):
                problems.append("%s/%s 目标值 %r 在文件里没有落地（仍是 %r）"
                                % (plan["component"], plan["variable"],
                                   plan["new"], plan["old"]))

    return checks, problems


@mcp.tool()
def plecs_patch_model(
    source_file: str,
    changes: dict[str, dict[str, str]],
    output_file: str | None = None,
    overwrite: bool = False
) -> str:
    """
    把改好的参数写回 .plecs 文件 —— RPC 没有 save，这是参数落盘的唯一路径。

    为什么需要它：set_component_parameters 只改 PLECS **内存**里的模型，
    XML-RPC 没有 save 方法，关掉窗口参数就丢了。本工具直接改文件文本，
    因此调好的参数能留下来。

    安全语义：
    - **只写新文件**：source_file 永不被覆盖（与 output_file 相同会被拒绝）；
    - 写盘前一次性校验全部元件名与参数名，任一项不合法就整体不写；
    - 写盘后重新解析新文件逐项对账：元件数、根级 Name（base64）、
      连线数、全部参数值、以及行级 diff 必须全部落在被改的元件块内；
    - 只替换 `Parameter { ... Value ... }` 的值行，其余文本逐字节保留；
    - 不改根级 Name，所以在 PLECS 里仍显示为原模型名（见返回的注意项）。

    source_file ：源 .plecs 绝对路径（只读）
    changes     ：{元件名: {参数名: 新值}}，元件名不要带模型前缀
                  例：{"R1": {"R": "30"}, "PID": {"Kp": "0.12", "Ki": "8.4"}}
    output_file ：输出路径；缺省落在 results/TEST 下、带时间戳
    overwrite   ：输出文件已存在时是否覆盖（默认拒绝）

    只支持顶层元件（子系统内部的元件不在范围内，用 plecs_inspect_schematic 确认）。
    """

    # ---------- 1. 输入校验（全部通过才动文件） ----------
    try:
        source = _validate_plecs_path(source_file)

    except ValueError as exc:
        return f"参数无效：{exc}"

    normalized, problem = _normalize_patch_changes(changes)

    if problem:
        return f"参数无效：{problem}"

    if output_file is not None:

        if not isinstance(output_file, str) or not output_file.strip():
            return "参数无效：output_file 必须是非空字符串或 None。"

        target = os.path.abspath(output_file.strip())

        if not target.lower().endswith(".plecs"):
            return (
                "参数无效：output_file 必须是 .plecs 文件，"
                f"收到：{os.path.basename(target)}"
            )

    else:
        target = _patch_output_path(source)

    if os.path.normcase(target) == os.path.normcase(source):
        return (
            "拒绝执行：output_file 与 source_file 是同一个文件。\n"
            "本工具只写新文件，绝不覆盖原始模型；请改一个输出路径。"
        )

    if os.path.exists(target) and not overwrite:
        return f"输出文件已存在：{target}\n需要覆盖请显式传 overwrite=True。"

    # ---------- 2. 解析源文件 ----------
    try:
        placer = _import_agent_module("agent.plecs.component_placer")
        document = placer.PlecsDocument.load(source)

    except Exception as exc:                                       # noqa: BLE001
        return f"解析 {os.path.basename(source)} 失败：{type(exc).__name__}: {exc}"

    patch_value = getattr(placer, "_patch_parameter_value", None)

    if patch_value is None:
        return (
            "当前 agent/plecs/component_placer.py 没有 _patch_parameter_value，"
            "本工具无法安全地只改值行，已停止（未写任何文件）。"
        )

    # ---------- 3. 定位元件与参数 ----------
    resolved: dict[str, str] = {}
    unresolved = []

    for name in normalized:

        actual = _match_component_name(document.by_name, name)

        if actual is None:
            unresolved.append(name)

        else:
            resolved[name] = actual

    if unresolved:
        available = "、".join(sorted(document.by_name)[:40])
        return (
            f"以下元件在 {os.path.basename(source)} 里找不到：{'、'.join(unresolved)}\n"
            f"可用元件（共 {len(document.by_name)} 个）：{available}\n"
            "提示：只支持顶层元件；名字里的换行写成真实换行或 \\n 两种都认；"
            "名字不确定时先用 plecs_inspect_schematic 看一眼。"
        )

    plans = []

    for name, params in normalized.items():

        block = document.by_name[resolved[name]]
        unknown = [variable for variable in params
                   if variable not in block.parameter_names()]

        if unknown:
            return (
                f"元件 {name} 没有参数：{'、'.join(unknown)}\n"
                f"它现有的参数是：{'、'.join(block.parameter_names()) or '（无）'}"
            )

        for variable, new_value in params.items():
            plans.append({
                "component": name,
                "block_name": block.name,
                "variable": variable,
                "old": block.parameter(variable),
                "new": new_value,
                "block": block,
            })

    # 打补丁会原地改写 document.lines，因此先留一份原文用于事后 diff
    origin_lines = list(document.lines)

    # ---------- 4. 逐个打补丁（只改 Value 行） ----------
    #
    # 同一元件的多个参数必须在**同一份** raw_lines 上连续修改：
    # block.raw_lines 只是 document.lines 的切片副本，改完不回写的话，
    # 第二个参数会重新基于旧文本修改，把第一个参数的改动整段丢掉
    # （整定一次要同时改 kp 与 ki，正是这么暴露出来的）。
    touched: list[tuple[int, int]] = []

    grouped: dict[int, list[dict]] = {}

    for plan in plans:
        grouped.setdefault(id(plan["block"]), []).append(plan)

    for group in grouped.values():

        block = group[0]["block"]
        raw_lines = list(block.raw_lines)

        for plan in group:

            if not patch_value(raw_lines, plan["variable"], plan["new"]):
                return (
                    f"内部错误：在 {plan['component']} 里找不到 "
                    f"{plan['variable']} 的 Value 行，已停止（未写任何文件）。"
                )

        document.lines[block.start_line:block.end_line + 1] = raw_lines
        block.raw_lines = list(raw_lines)
        touched.append((block.start_line, block.end_line))

    # ---------- 5. 写盘 ----------
    try:
        written = document.save(target, [], overwrite=overwrite)

    except Exception as exc:                                       # noqa: BLE001
        return f"写盘失败：{type(exc).__name__}: {exc}\n目标：{target}"

    # ---------- 6. 自证 ----------
    checks, problems = _verify_patched_model(
        origin_lines, str(written), document, plans, touched
    )

    lines = [
        ("参数已写入新文件（源模型未被修改）" if not problems
         else "已写出新文件，但自证发现问题 —— 请不要直接使用这个文件"),
        f"  源文件：{source}",
        f"  新文件：{written}",
        "",
        "改动明细：",
    ]

    lines.extend(
        "  %s.%s：%s → %s"
        % (plan["component"], plan["variable"], plan["old"], plan["new"])
        for plan in plans
    )

    lines.append("")
    lines.append("自证（重新解析新文件逐项对账）：")
    lines.extend(f"  ✓ {item}" for item in checks)
    lines.extend(f"  ✗ {item}" for item in problems)

    lines.extend([
        "",
        "注意：",
        "  * 写盘 ≠ 生效：PLECS 内存里仍是旧参数，要重新载入才生效：",
        f'      plecs_open_model(model_file="{written}", confirm_open=True)',
        "  * 新文件的根级 Name 保持原样，所以在 PLECS 里仍显示为原模型名；",
        "    若原模型还开着，建议先关掉它，避免两个同名模型混淆。",
        "  * 载入会替换 PLECS 当前文档：有未保存修改时请先按 Ctrl+S。",
    ])

    return "\n".join(lines)


# ==================================================
# 4.3 闭环 PI 整定（V7.2：把 agent/tuning/engine.py 的 AutoTuner 暴露成工具）
# ==================================================

# 一次调用允许的候选仿真次数上限。
# 单次候选仿真 ≈ 1 s 仿真时长 + 指标计算，6 次约 1~2 分钟；给到 30
# 意味着一次调用可能跑十几分钟，因此这里硬性封顶而不是靠调用方自觉。
TUNE_MAX_ROUNDS_LIMIT = 30

# 整定日志目录（与 agent/logs 保持一致，和其他运行日志放在一起）
TUNE_LOG_DIR = os.path.join(AGENT_ROOT, "agent", "logs")

# 整定结果的落盘根目录
TUNE_BASE_DIR = os.path.join(RESULTS_DIR, "auto_tuning")

# 本地工具通道的函数表（定义在四个工具函数之后，见下方赋值）
_LOCAL_TOOL_HANDLERS = {
    "get_component": None,
    "set_component_parameters": None,
    "simulate_model": None,
    "analyze_waveform": None,
}


def _fmt_tuning_value(value, unit: str = "", digits: int = 4,
                      scale: float = 1.0) -> str:
    """整定报告用的数值格式化；None 一律显示“不可用”而不是猜测值。"""

    if value is None:
        return "不可用"

    try:
        number = float(value) * scale

    except (TypeError, ValueError):
        return "不可用"

    if not math.isfinite(number):
        return "不可用"

    return f"{number:.{digits}g}{unit}"


def _format_tuning_safety_report(result: dict, elapsed_s: float,
                                 log_path: str, task_id: str,
                                 model_name: str) -> str:
    """格式化“只做安全检查”模式的返回文本（不评价控制好坏）。"""

    staging = result.get("staging") or {}
    outcomes = staging.get("outcomes") or []
    safety = result.get("safety_report") or {}
    params = result.get("params") or {}

    lines = [
        "闭环 PI 整定 —— 仅安全检查（未做参数搜索）",
        f"  任务 ID  ：{task_id}",
        f"  模型     ：{model_name}",
        f"  结论     ：{'安全检查通过' if result.get('ok') else '安全检查未通过'}",
        f"  静态检查 ：{safety.get('conclusion') or '不可用'}",
        f"  用时     ：{elapsed_s:.1f} s",
    ]

    voltage = params.get("voltage") or {}
    current = params.get("current") or {}

    if voltage or current:
        lines.append(
            "  当前参数 ：电压环 Kp=%s/Ki=%s ｜ 电流环 Kp=%s/Ki=%s"
            % (_fmt_tuning_value(voltage.get("kp")),
               _fmt_tuning_value(voltage.get("ki")),
               _fmt_tuning_value(current.get("kp")),
               _fmt_tuning_value(current.get("ki")))
        )

    lines += ["", "———— 分阶段试运行 ————"]

    if outcomes:
        for item in outcomes:
            verdict = "通过" if item.get("passed") else "异常"
            detail = "；".join(item.get("reasons") or []) or "-"
            lines.append(
                "  %s → run %s：|iL|峰值=%s，尾段均值=%s，%s（%s）"
                % (_fmt_tuning_value(item.get("stop_s"), " s", 3),
                   item.get("run_id"),
                   _fmt_tuning_value(item.get("i_abs_max"), " A"),
                   _fmt_tuning_value(item.get("v_tail_mean"), " V"),
                   verdict, detail)
            )

    else:
        lines.append("  没有产生试运行记录（可能在第 1 步就中止了）")

    lines += [
        "",
        f"日志：{log_path}",
        "说明：本模式只验证“能否读写 PI + 短时仿真是否异常”，"
        "不评价控制好坏，也不写任何模型文件。",
    ]

    return "\n".join(lines)


def _tuning_v81_section(summary: dict) -> list:
    """V8.1 执行细节：耗时拆分 / 短窗口复核 / warm start。

    只渲染本任务真实产生过的字段——缺字段就不打印这一段，
    绝不填默认值，避免报告里出现「看着跑过、其实没跑」的内容。
    """

    lines: list = []

    # ---------- 耗时拆分 ----------
    timing = summary.get("timing") or {}

    if timing:

        lines += ["", "———— 耗时拆分 ————"]
        lines.append(
            "  总墙钟 %s s，其中仿真 %s s / %s 次"
            "（其余为 LLM 决策、参数读写与波形分析）"
            % (_fmt_tuning_value(timing.get("wall_seconds")),
               _fmt_tuning_value(timing.get("sim_seconds")),
               timing.get("sim_count")))

        merged = ("（预检已与首个安全阶段合并，不多跑一次）"
                  if timing.get("precheck_merged") else "")

        lines.append(
            "  候选评分窗口 %s s；完整窗口 %s s；完整复核前 %s 名；"
            "安全预检 %s s%s"
            % (_fmt_tuning_value(timing.get("scoring_stop_s")),
               _fmt_tuning_value(timing.get("full_stop_s")),
               _fmt_tuning_value(timing.get("verify_top_k")),
               _fmt_tuning_value(timing.get("precheck_stop_s")), merged))

        lines.append(
            "  仿真构成：候选 %s 次 + 安全 %s 次 + 复核 %s 次（基准与最终复现另计）"
            % (_fmt_tuning_value(timing.get("candidate_sims")),
               _fmt_tuning_value(timing.get("safety_sims")),
               _fmt_tuning_value(timing.get("verify_sims"))))

    # ---------- warm start ----------
    warm = summary.get("warm_start")

    if isinstance(warm, dict) and warm:

        lines += ["", "———— warm start（电路指纹）————"]

        if warm.get("available"):
            lines.append("  电路指纹：%s" % warm.get("fingerprint"))
            lines.append("  历史命中：%s 条（同模型、同电路）"
                         % _fmt_tuning_value(warm.get("matched")))

            for item in (warm.get("candidates") or [])[:3]:
                # 结构由 memory._quad_params 决定：
                # {"voltage": {"kp","ki"}, "current": {"kp","ki"}}
                params = item.get("params") or {}
                volt = params.get("voltage") or {}
                curr = params.get("current") or {}
                settle = (item.get("objectives") or {}).get("settle_s")

                lines.append(
                    "  · %s（%s，历史调节时间 %s）"
                    "：电压环 Kp=%s/Ki=%s ｜ 电流环 Kp=%s/Ki=%s"
                    % (item.get("task_id"),
                       "同模型" if item.get("same_model") else "同电路异模型",
                       _fmt_tuning_value(settle, " ms", 4, 1000.0),
                       _fmt_tuning_value(volt.get("kp")),
                       _fmt_tuning_value(volt.get("ki")),
                       _fmt_tuning_value(curr.get("kp")),
                       _fmt_tuning_value(curr.get("ki"))))

            lines.append("  采用：%s" % (warm.get("reason")
                                       or "以历史最优作为本轮起点"))

        else:
            lines.append("  未命中：%s" % (warm.get("reason") or "无可用记录"))

    # ---------- 短窗口复核 ----------
    verify = summary.get("shortlist_verify")

    if isinstance(verify, dict):

        lines += ["", "———— 短窗口复核 ————"]

        if verify.get("skipped"):
            lines.append("  已跳过：%s" % (verify.get("reason") or "未启用"))

        else:
            rechecked = verify.get("rechecked") or []

            lines.append(
                "  短窗口 %s s 粗筛 → 完整窗口 %s s 复核前 %d 名"
                % (_fmt_tuning_value(verify.get("short_window_s")),
                   _fmt_tuning_value(verify.get("full_window_s")),
                   len(rechecked)))

            for item in rechecked:
                suffix = ("，已改用为该轮最优" if item.get("became_best")
                          else "，未改变历史最优")

                lines.append(
                    "  · 短窗第 %s 名：短 rank=%s → 整窗 rank=%s，可行=%s%s"
                    % (_fmt_tuning_value(item.get("short_rank")),
                       item.get("short_rank_key"), item.get("full_rank_key"),
                       "是" if item.get("full_feasible") else "否", suffix))

            lines.append("  结论：%s"
                         % (verify.get("note")
                            or ("短窗口排序被推翻，已改用完整窗口最优"
                                if verify.get("changed_best")
                                else "短窗口排序未被推翻")))

    return lines


def _format_tuning_report(summary: dict, elapsed_s: float,
                          log_path: str, json_path: str,
                          md_path: str, save_section: str = "") -> str:
    """格式化完整整定的返回文本：结论在前，指标与轮次在后。

    save_section：V7.6 落盘结果块（save_to_file=True 时由调用方生成）。
                  为空的含义是「本次没有落盘」，此时仍然如实说明
                  「PI 只在内存里」——不留误导性的假象。
    """

    goals = summary.get("goals") or {}
    metrics = summary.get("final_metrics") or {}
    obj = summary.get("final_objectives") or {}
    checks = summary.get("final_checks") or {}

    lines = [
        "闭环 PI 整定（真实仿真驱动）",
        f"  任务 ID  ：{summary.get('task_id')}",
        f"  模型     ：{summary.get('model_name')}"
        f"（{summary.get('model_file')}）",
        f"  结论     ：{summary.get('verdict')}",
        f"  最终参数 ：{summary.get('final_params_text')}",
        f"  起始参数 ：{summary.get('initial_source')}",
        f"  停止原因 ：{summary.get('stop_reason')}",
        f"  仿真次数 ：候选 {summary.get('candidate_sims')} 次"
        f"（上限 {summary.get('max_candidates')}）"
        f" + 短时安全试运行 {summary.get('safety_sims')} 次",
        f"  用时     ：{elapsed_s:.1f} s",
        "",
        "———— 最终指标 ————",
        "  稳态均值      ：%s（目标 %s，误差 %s，上限 %s）"
        % (_fmt_tuning_value(metrics.get("V_tail_mean"), " V"),
           _fmt_tuning_value(goals.get("v_ref"), " V"),
           _fmt_tuning_value(metrics.get("V_tail_error_pct"), " %"),
           _fmt_tuning_value(goals.get("ss_err_pct_max"), " %")),
        "  调节时间      ：%s（目标 ≤%s）"
        % (_fmt_tuning_value(obj.get("settle_s"), " ms", 4, 1000.0),
           _fmt_tuning_value(goals.get("settle_max_s"), " ms", 4, 1000.0)),
        "  低频超调      ：%s（目标 ≤%s）"
        % (_fmt_tuning_value(obj.get("overshoot_pct"), " %"),
           _fmt_tuning_value(goals.get("overshoot_pct_max"), " %")),
        "  启动 |iL| 峰值：%s（目标 ≤%s）"
        % (_fmt_tuning_value(metrics.get("i_abs_max"), " A"),
           _fmt_tuning_value(goals.get("i_peak_max_a"), " A")),
        "  稳定判定带    ：±%s"
        % _fmt_tuning_value(goals.get("band"), " %", 3, 100.0),
        "",
        "———— 检查项 ————",
    ]

    order = ("voltage", "overshoot", "ss_error", "no_oscillation",
             "current", "low_side")

    if checks:
        parts = ["%s=%s" % (key, "通过" if checks.get(key) else "未通过")
                 for key in order if key in checks]
        parts += ["%s=%s" % (key, "通过" if value else "未通过")
                  for key, value in checks.items() if key not in order]
        lines.append("  " + "；".join(parts))

    else:
        lines.append("  未产生检查项")

    lines += _tuning_v81_section(summary)

    rounds = summary.get("rounds") or []

    if rounds:
        lines += ["", "———— 轮次（共 %d 条，显示最近 5 条）————" % len(rounds)]

        for row in rounds[-5:]:
            note = (row.get("note") or row.get("agent_strategy")
                    or row.get("agent_analysis") or "")
            lines.append(
                "  #%s %s：vKp=%s/vKi=%s/iKp=%s/iKi=%s → "
                "超调 %s，稳态误差 %s%s"
                % (row.get("round_index"), row.get("kind"),
                   _fmt_tuning_value(row.get("v_kp")),
                   _fmt_tuning_value(row.get("v_ki")),
                   _fmt_tuning_value(row.get("i_kp")),
                   _fmt_tuning_value(row.get("i_ki")),
                   _fmt_tuning_value(row.get("overshoot_pct"), " %"),
                   _fmt_tuning_value(row.get("ss_err_pct"), " %"),
                   ("；" + str(note)[:80]) if note else "")
            )

    conclusions = summary.get("conclusions") or []

    if conclusions:
        lines += ["", "———— 结论清单 ————"]
        lines += ["  · %s" % item for item in conclusions[:8]]

    lines += [
        "",
        f"结果文件：{json_path}",
        f"          {md_path}",
        f"日志    ：{log_path}",
    ]

    if save_section:
        lines += ["", save_section]

    else:
        lines += [
            "说明：整定不保存、不覆盖任何 .plecs 文件；"
            "最终 PI 只存在于 PLECS 内存与本结果文件里。",
            "需要落盘请加 save_to_file=True"
            "（会另写一个新文件，绝不覆盖源模型）。",
        ]

    return "\n".join(lines)


# ==================================================
# 4.6 整定结果落盘（V7.6）
#
# 整定只改 PLECS 内存，XML-RPC 没有 save —— 关掉窗口 PI 就没了。
# 这里把最优 PI 交给 plecs_patch_model 写成新文件，从而把
# 「理论初值 → 仿真 → 分析 → 调 PI → 再仿真 → 达标」这条闭环的
# 最后一环接上：达标之后参数能落下来。
# ==================================================

def _tuning_component_name(model_name: str, component_path: str) -> str:
    """从 "模型名/元件名" 里剥掉模型名前缀，只留 patch_model 认的元件名。

    元件名本身可能**含换行符**（PLECS 里 "Continuous PID\\nController1"），
    所以这里只去掉前缀与前导斜杠，绝不去 strip 空白/换行。
    """

    text = str(component_path or "")
    prefix = str(model_name or "")

    if prefix and text.startswith(prefix):
        text = text[len(prefix):]

    return text.lstrip("/")


def _pid_parameter_keys(block) -> tuple:
    """在一个 PID 元件里认出 kp / ki 的**真实**参数名。

    不同元件库大小写不同（实测 PLECS 自带 Continuous PID 是 kp / ki，
    有些库写 Kp / Ki）。认不出就返回问题描述，由调用方如实报告，
    不去猜一个名字然后写坏文件。
    """

    try:
        names = list(block.parameters_dict())

    except Exception as exc:                                       # noqa: BLE001
        return None, None, "无法读取该元件的参数表（%s）" % exc

    lowered = {name.lower(): name for name in names}
    kp_key = lowered.get("kp")
    ki_key = lowered.get("ki")

    if kp_key and ki_key:
        return kp_key, ki_key, ""

    return None, None, (
        "该元件没有 kp / ki 参数（实际参数：%s）"
        % (", ".join(names[:12]) if names else "空"))


def _tuning_save_section(summary: dict, model_name: str, model_file: str,
                         ctrl_voltage: str, ctrl_current: str,
                         output_file: str | None) -> str:
    """把最优 PI 落成新的 .plecs 文件，返回可直接读的结果块。

    安全性全部复用 plecs_patch_model：只写新文件、写盘前一次性校验、
    写盘后重新解析新文件逐项对账。这里只负责「定位两个 PID + 取值」。
    """

    params = summary.get("final_params") or {}
    voltage = params.get("voltage") or {}
    current = params.get("current") or {}

    if not voltage or not current:
        return ("【落盘（未执行）】\n"
                "整定结果里没有 final_params（voltage / current），"
                "无法落盘。这通常意味着整定在写出结论前就中止了，"
                "请先看上面的结论与日志。")

    try:
        placer = _import_agent_module("agent.plecs.component_placer")
        document = placer.PlecsDocument.load(model_file)

    except Exception as exc:                                       # noqa: BLE001
        return ("【落盘（未执行）】\n"
                "解析 %s 失败：%s: %s\n未写任何文件。"
                % (os.path.basename(model_file), type(exc).__name__, exc))

    targets = []

    for label, path, want in (("电压环", ctrl_voltage, voltage),
                              ("电流环", ctrl_current, current)):

        tail = _tuning_component_name(model_name, path)

        if tail in document.by_name:
            actual = tail

        else:
            actual = _match_component_name(document.by_name, tail)

        if actual is None:

            hint = ""

            if "/" in tail:
                hint = ("（路径里还有 “/”，说明这个 PID 位于子系统内部；"
                        "plecs_patch_model 只支持顶层元件）")

            similar = [name for name in document.by_name
                       if "pid" in name.lower() or "controller" in name.lower()]

            return ("【落盘（未执行）】\n"
                    "%s 的元件 %r 在 %s 的顶层找不到%s。\n"
                    "顶层里像 PID 的元件：%s\n"
                    "未写任何文件。"
                    % (label, tail, os.path.basename(model_file), hint,
                       "、".join(repr(n) for n in similar[:6]) or "（无）"))

        block = document.by_name[actual]
        kp_key, ki_key, problem = _pid_parameter_keys(block)

        if problem:
            return ("【落盘（未执行）】\n"
                    "%s 的元件 %r %s\n未写任何文件。"
                    % (label, actual, problem))

        targets.append((label, actual, kp_key, ki_key, want))

    used = [item[1] for item in targets]

    if len(set(used)) != len(used):
        return ("【落盘（未执行）】\n"
                "ctrl_voltage 与 ctrl_current 解析到了同一个元件 %r，"
                "同一个 PID 不可能同时是电压环和电流环。\n"
                "请核对这两个路径后重试；未写任何文件。" % used[0])

    changes: dict = {}
    lines = ["【落盘结果】", "源文件：%s（只读，不会被覆盖）" % model_file]

    for label, actual, kp_key, ki_key, want in targets:

        try:
            kp_value = float(want.get("kp"))
            ki_value = float(want.get("ki"))

        except (TypeError, ValueError):
            return ("【落盘（未执行）】\n"
                    "%s 的最优参数不是数值：%r\n未写任何文件。"
                    % (label, want))

        if not (math.isfinite(kp_value) and math.isfinite(ki_value)):
            return ("【落盘（未执行）】\n"
                    "%s 的最优参数含非有限值（kp=%r, ki=%r）。\n"
                    "未写任何文件。" % (label, kp_value, ki_value))

        changes[actual] = {
            kp_key: "%.10g" % kp_value,
            ki_key: "%.10g" % ki_value,
        }

        lines.append("%s：%r → %s=%.10g，%s=%.10g"
                     % (label, actual, kp_key, kp_value, ki_key, ki_value))

    text = plecs_patch_model(model_file, changes,
                             output_file=output_file, overwrite=False)

    lines += ["", "plecs_patch_model 的返回：", text]

    # 只认它的明确成功语。「不含失败字样」不足以证明写对了 ——
    # 自证发现问题时它的文案里并没有「失败」两个字，仍然是坏文件。
    wrote = "参数已写入新文件" in text

    if wrote:
        lines += [
            "",
            "下一步：用 plecs_open_model 载入这个新文件即可看到已落盘的 PI；"
            "注意文件里的根级 Name 未被改动，所以在 PLECS 里仍显示原模型名。",
        ]

    else:
        lines += [
            "",
            "结论：参数**没有**落盘，PLECS 内存里的 PI 仍然有效，"
            "关掉窗口就会丢。请按上面的错误修正后重试。",
        ]

    return "\n".join(lines)


def _run_coroutine_blocking(coro):
    """在同步工具里把一个协程跑完，返回结果。

    正常情况下工具函数跑在 FastMCP 的工作线程里，没有活动事件循环，
    直接 asyncio.run 即可。但若调用方本身就在事件循环线程里（例如脚本
    直接调本模块函数、或某些版本的 FastMCP 直接把同步函数放进 loop），
    asyncio.run 会抛 "cannot be called from a running event loop"。
    这时另起一个线程跑，把结果带回当前线程 —— 引擎是纯阻塞 I/O，
    跨线程执行不会有额外副作用（latest_simulation 是单次赋值）。
    """

    try:
        asyncio.get_running_loop()

    except RuntimeError:
        return asyncio.run(coro)

    outcome: dict = {}

    def _worker() -> None:
        try:
            outcome["value"] = asyncio.run(coro)

        except BaseException as exc:                               # noqa: BLE001
            outcome["error"] = exc

    thread = threading.Thread(target=_worker, name="plecs_tune_pi")
    thread.start()
    thread.join()

    if "error" in outcome:
        raise outcome["error"]

    return outcome.get("value")


# 本地通道在四个工具函数都已定义之后才能填表
_LOCAL_TOOL_HANDLERS.update({
    "get_component": get_component,
    "set_component_parameters": set_component_parameters,
    "simulate_model": simulate_model,
    "analyze_waveform": analyze_waveform,
})


@mcp.tool()
def plecs_tune_pi(
    model_name: str,
    model_file: str,
    ctrl_voltage: str,
    ctrl_current: str,
    goal: str = "",
    v_ref: float | None = None,
    band_pct: float = 2.0,
    overshoot_max_pct: float = 2.0,
    ss_err_max_pct: float = 1.0,
    settle_max_ms: float | None = None,
    i_peak_max_a: float | None = None,
    max_rounds: int = 6,
    full_stop_s: float = 1.0,
    fc_i_hz: float = 1000.0,
    fc_v_hz: float = 100.0,
    plant: str = "vin",
    load_component: str = "",
    start_params: str = "",
    safety_only: bool = False,
    reload_model: bool = True,
    max_step_s: float | None = None,
    save_to_file: bool = False,
    save_output_file: str | None = None,
    scoring_stop_s: float = 0.0,
    verify_top_k: int = 2,
    warm_start: str = "off",
) -> str:
    """
    对**已存在的双闭环模型**做 PI 整定：真实仿真闭环迭代，不是算公式。

    内部调用 agent/tuning/engine.py 的 AutoTuner：
        重载模型 → 读电路参数算理论初值 → 静态安全检查 → 分阶段短时试运行
        → 多轮「仿真 → 算指标 → LLM 决定下一组 Kp/Ki → 写入回读」
        → 取历史最优完整复现 → summary.json/md + 实验记忆落盘。

    适用前提（缺一不可）：
      1. PLECS 运行中且 XML-RPC Server 已开（localhost:1080）；
      2. 模型是**双闭环**：一个电压外环 PID + 一个电流内环 PID，
         两者都只调 kp/ki（kd 固定写 0）；
      3. 你知道这两个 PID 的元件路径（见 ctrl_voltage / ctrl_current）。

    ⚠ 副作用与耗时（务必先读）：
      - **会替换 PLECS 当前打开的模型**：reload_model=True 先 close 再 load，
        未保存的修改会丢；
      - **不保存任何 .plecs 文件**：最终 PI 只留在 PLECS 内存与结果文件里；
      - **耗时随 max_rounds 线性增长**：默认 6 轮约 1~3 分钟，30 轮可能十几分钟，
        期间本 MCP Server 不响应其他请求；
      - 完整整定需要 LLM 配置（项目根 .env 的 PLECS_AGENT_API_KEY 等）。
        拿不到配置时请传 safety_only=True，该路径不需要 LLM。

    最少只填前 4 个参数；其余留空即用默认目标（Vref 由 goal 解析，否则 60 V）。

    model_name      ：PLECS 内部模型名（不是文件名）
    model_file      ：磁盘 .plecs 绝对路径，仅用于 close→load 重载
    ctrl_voltage    ：电压外环 PID 元件路径，如
                      "双向DCDC/Continuous PID\\nController1"（路径里是真实换行符）
    ctrl_current    ：电流内环 PID 元件路径
    goal            ：一句话控制目标，由 agent/optimizer/goal_parser.py 确定性解析，
                      如 "把高压母线稳定在 60V，超调不超过 2%"
    v_ref           ：母线电压参考（V）；显式值优先于 goal 解析结果
    band_pct        ：稳态判定带（%），须在 (0, 50)，默认 2
    overshoot_max_pct / ss_err_max_pct：超调与稳态误差上限（%），默认 2 / 1
    settle_max_ms   ：调节时间硬目标（ms）；不填则只作软目标
    i_peak_max_a    ：启动电感电流峰值硬目标（A）；不填则只作软目标
    max_rounds      ：候选仿真次数上限，1..30，默认 6
    full_stop_s     ：最终复现的完整仿真时长（s），默认 1.0
    fc_i_hz / fc_v_hz：理论初值的电流环 / 电压环穿越频率（Hz），须 0<fc_v<fc_i
    plant           ：电流环公式参考电压，"vin"（降压侧）或 "vout"（升压侧）
    load_component  ：负载电阻元件名（理论计算取 R 用）；留空则由引擎自行识别
    start_params    ：起始参数 "vkp,vki,ikp,iki"；给了就跳过理论计算阶段
    safety_only     ：只做「重载 + 读写回读 + 静态检查 + 分阶段试运行」，
                      不搜索参数、不需要 LLM —— 用来先确认链路通不通
    reload_model    ：是否 close→load 重载；False 时直接用 PLECS 内存里的模型
    max_step_s      ：覆盖仿真 MaxStep（s）；不填用模型自身设置
    scoring_stop_s  ：候选评分窗口（s），默认 0.0 = 关闭（候选也跑完整 full_stop_s）。
                      为什么会想要它（2026-11-10 实测，单相全桥整流_layout）：
                          1 s 仿真 **17.5 s**，0.3 s 只要 5.7 s，0.1 s 只要 1.9 s
                          —— 求解时间随仿真时长线性增长，是整定慢的唯一大头。
                      安全边界（不会让短窗口污染最终结论）：
                          * 基准仿真与候选跑**同一窗口**（口径一致，可直接比较）；
                          * 候选轮不落盘（persist=none），波形留在内存供 analyze/plot；
                          * tune 结束后对短窗口排名前 verify_top_k 名各跑一次
                            **完整窗口**，用完整窗口评价重排 —— 最终结论只认完整窗口；
                          * finalize 用完整窗口复现历史最优，若复核已跑过同一组
                            参数则直接复用那次仿真，不重复跑；
                          * 评价窗口 = 本次实际仿真窗口（不再是固定 full_stop_s），
                            短窗口下算出的调节时间只代表这段时间，不会被当成
                            完整 1 s 的结论。
    verify_top_k    ：短窗口粗筛后完整复核前 N 名（默认 2）。
                      0 = 不复核（最快，但短窗口排序可能错过真正最优）；
                      N 名中第 1 名与 finalize 的复现重合、会命中仿真缓存，
                      所以实际额外开销是 (N-1) 次完整仿真。
                      候选本来就跑在完整窗口上（scoring_stop_s=0）时自动跳过。
    warm_start      ：按**电路指纹**复用历史已达标参数作为起始参数（默认 "off"）。
                      "auto" 时：指纹（L/r/C/R/Vin/Vout/fsw + 拓扑）与历史记录
                      完全一致、且该记录 success=true，才用它做起始参数；
                      电路参数不全 / 指纹不匹配 / 历史未达标 → 保持理论初值，
                      绝不按模型名猜。命中后仍要过分阶段安全试运行与完整窗口
                      复核，不通过就立刻退回理论初值并如实记录。
                      需要读取电路参数，因此与 start_params 互斥。
    save_to_file    ：整定成功后把最优 PI **写进一个新的 .plecs 文件**（默认 False）。
                      为什么需要它：整定只改 PLECS **内存**，XML-RPC 没有 save，
                      关掉窗口参数就丢了。落盘复用 plecs_patch_model，
                      因此源文件永不被覆盖、写盘后会重新解析新文件逐项对账。
                      只认**顶层** PID 元件；PID 在子系统内部时会如实报错，
                      不会去猜文件里同名元件的归属。
                      只在完整整定时生效（safety_only=True 不产生 PI 结论）。
    save_output_file：落盘目标路径（.plecs）；不填则落在 results/TEST 下、
                      以源模型名 + 时间戳命名。与 model_file 相同会被拒绝。
    """

# ==================================================

    # ---------- 1. 标识与路径校验 ----------
    if not isinstance(model_name, str) or not model_name.strip():
        return "参数无效：model_name 不能为空（要 PLECS 内部模型名）"

    model_name = model_name.strip()

    try:
        model_path = _validate_plecs_path(model_file)

    except ValueError as exc:
        return f"参数无效：{exc}"

    ctrl_voltage = (ctrl_voltage or "").strip()
    ctrl_current = (ctrl_current or "").strip()

    if not ctrl_voltage:
        return (
            "参数无效：ctrl_voltage 不能为空，应给出电压外环 PID 的元件路径，"
            f"例如 {model_name}/Continuous PID（子元件名之间用换行符分隔）"
        )

    if not ctrl_current:
        return (
            "参数无效：ctrl_current 不能为空，应给出电流内环 PID 的元件路径，"
            f"例如 {model_name}/Continuous PID（子元件名之间用换行符分隔）"
        )

    if not ctrl_voltage.startswith(model_name) \
            or not ctrl_current.startswith(model_name):
        return (
            "参数无效：ctrl_voltage / ctrl_current 必须以 model_name 开头。"
            f"model_name={model_name!r}，"
            f"ctrl_voltage={ctrl_voltage!r}，ctrl_current={ctrl_current!r}"
        )

    # ---------- 2. 数值校验 ----------
    positive_inputs = {
        "full_stop_s": full_stop_s,
        "fc_i_hz": fc_i_hz,
        "fc_v_hz": fc_v_hz,
        "overshoot_max_pct": overshoot_max_pct,
        "ss_err_max_pct": ss_err_max_pct,
    }

    for name, value in positive_inputs.items():
        try:
            number = float(value)

        except (TypeError, ValueError):
            return f"参数无效：{name} 必须是数值，收到 {value!r}"

        if not math.isfinite(number) or number <= 0.0:
            return f"参数无效：{name} 必须是正的有限数值，收到 {value!r}"

    try:
        band_value = float(band_pct)

    except (TypeError, ValueError):
        return f"参数无效：band_pct 必须是数值，收到 {band_pct!r}"

    if not math.isfinite(band_value) or not 0.0 < band_value < 50.0:
        return f"参数无效：band_pct 必须在 (0, 50) 之间，收到 {band_pct!r}"

    optional_inputs = {
        "v_ref": v_ref,
        "settle_max_ms": settle_max_ms,
        "i_peak_max_a": i_peak_max_a,
        "max_step_s": max_step_s,
    }

    for name, value in optional_inputs.items():
        if value is None:
            continue

        try:
            number = float(value)

        except (TypeError, ValueError):
            return f"参数无效：{name} 必须是数值或省略，收到 {value!r}"

        if not math.isfinite(number) or number <= 0.0:
            return f"参数无效：{name} 必须是正的有限数值或省略，收到 {value!r}"

    try:
        rounds = int(max_rounds)

    except (TypeError, ValueError):
        return f"参数无效：max_rounds 必须是整数，收到 {max_rounds!r}"

    if not 1 <= rounds <= TUNE_MAX_ROUNDS_LIMIT:
        return (
            f"参数无效：max_rounds 必须在 1..{TUNE_MAX_ROUNDS_LIMIT} 之间，"
            f"收到 {max_rounds!r}（该上限用于防止一次调用跑到几十分钟）"
        )

    # scoring_stop_s（V8.0）：0 表示关闭；>0 时必须短于 full_stop_s，
    # 否则没有任何提速意义，直接说清楚而不是静默忽略
    try:
        scoring_stop = float(scoring_stop_s or 0.0)

    except (TypeError, ValueError):
        return f"参数无效：scoring_stop_s 必须是数值，收到 {scoring_stop_s!r}"

    if not math.isfinite(scoring_stop) or scoring_stop < 0.0:
        return (
            "参数无效：scoring_stop_s 必须 >= 0（0 表示关闭），"
            f"收到 {scoring_stop_s!r}"
        )

    full_stop = float(full_stop_s) if full_stop_s is not None else 1.0

    if 0.0 < scoring_stop >= full_stop:
        return (
            "参数无效：scoring_stop_s 必须短于 full_stop_s，"
            f"收到 scoring_stop_s={scoring_stop!r}、full_stop_s={full_stop!r}"
        )

    if float(fc_v_hz) >= float(fc_i_hz):
        return (
            "参数无效：需要 fc_v_hz < fc_i_hz（电压环必须比电流环慢），"
            f"收到 fc_v_hz={fc_v_hz!r}，fc_i_hz={fc_i_hz!r}"
        )

    plant_key = (plant or "").strip().lower()

    if plant_key not in ("vin", "vout"):
        return f"参数无效：plant 只能是 \"vin\" 或 \"vout\"，收到 {plant!r}"

    initial_values = None

    if start_params and str(start_params).strip():
        raw_start = str(start_params).replace(";", ",").strip()

        try:
            initial_values = [float(x) for x in raw_start.split(",")]

        except ValueError:
            return (
                "参数无效：start_params 需要 \"vkp,vki,ikp,iki\" 形式的"
                f"4 个逗号分隔数值，收到 {start_params!r}"
            )

        if len(initial_values) != 4 or any(
                not math.isfinite(value) or value <= 0.0
                for value in initial_values):
            return (
                "参数无效：start_params 需要 4 个正的有限数值"
                f"（vkp,vki,ikp,iki），收到 {start_params!r}"
            )

    # ---------- 3. 模块导入（失败即返回，此时还没触碰 PLECS） ----------
    try:
        engine_mod = _import_agent_module("agent.tuning.engine")
        params_mod = _import_agent_module("agent.tuning.params")
        metrics_mod = _import_agent_module("agent.tuning.metrics")
        bridge_mod = _import_agent_module("agent.tuning.bridge")
        optimizer_mod = _import_agent_module("agent.optimizer")
        loop_mod = _import_agent_module("agent.agent_loop")

    except Exception as exc:                                       # noqa: BLE001
        return f"整定模块加载失败：{type(exc).__name__}: {exc}"

    # ---------- 4. 控制目标：显式值 > goal 解析值 > 默认值 ----------
    # 注意签名里的默认值（2.0 / 1.0 / 2.0）本身视为“未指定”，
    # 这样 goal 里写的目标才不会被签名默认值悄悄盖掉。
    goal_text = (goal or "").strip()
    spec = None

    if goal_text:
        try:
            spec = optimizer_mod.parse_goal(goal_text)

        except Exception as exc:                                   # noqa: BLE001
            return (
                f"控制目标解析失败：{type(exc).__name__}: {exc}\n"
                "可以省略 goal，改用 v_ref / overshoot_max_pct 等显式参数。"
            )

    if v_ref is not None:
        goal_v_ref = float(v_ref)
    elif getattr(spec, "v_ref", None) is not None:
        goal_v_ref = float(spec.v_ref)
    else:
        goal_v_ref = 60.0

    if band_value != 2.0:
        goal_band = band_value / 100.0
    elif getattr(spec, "band_pct", None) is not None:
        goal_band = float(spec.band_pct) / 100.0
    else:
        goal_band = 0.02

    if float(overshoot_max_pct) != 2.0:
        goal_overshoot = float(overshoot_max_pct)
    elif getattr(spec, "overshoot_pct_max", None) is not None:
        goal_overshoot = float(spec.overshoot_pct_max)
    else:
        goal_overshoot = 2.0

    if float(ss_err_max_pct) != 1.0:
        goal_ss_err = float(ss_err_max_pct)
    elif getattr(spec, "ss_err_pct_max", None) is not None:
        goal_ss_err = float(spec.ss_err_pct_max)
    else:
        goal_ss_err = 1.0

    if settle_max_ms is not None:
        goal_settle_s = float(settle_max_ms) / 1000.0
    elif getattr(spec, "settle_max_s", None) is not None:
        goal_settle_s = float(spec.settle_max_s)
    else:
        goal_settle_s = None

    if i_peak_max_a is not None:
        goal_i_peak = float(i_peak_max_a)
    elif getattr(spec, "i_peak_max_a", None) is not None:
        goal_i_peak = float(spec.i_peak_max_a)
    else:
        goal_i_peak = None

    try:
        goals = metrics_mod.Goals(
            v_ref=goal_v_ref,
            band=goal_band,
            overshoot_pct_max=goal_overshoot,
            ss_err_pct_max=goal_ss_err,
            settle_max_s=goal_settle_s,
            i_peak_max_a=goal_i_peak,
        )

    except Exception as exc:                                       # noqa: BLE001
        return f"控制目标组装失败：{type(exc).__name__}: {exc}"

    if not 0.0 < goals.band < 0.5:
        return (
            "参数无效：稳定判定带必须在 (0, 50)%%，"
            f"当前 {goals.band * 100.0:.4g}%"
        )

    # ---------- 5. 起始参数 ----------
    initial = params_mod.ParamSet(1.0, 1.0, 1.0, 1.0)
    use_theory = True

    if initial_values is not None:
        initial = params_mod.ParamSet(*initial_values)
        use_theory = False

    # ---------- 5b. V8.1：短窗口复核与 warm start ----------
    try:
        verify_k = int(verify_top_k)

        if float(verify_top_k) != float(verify_k):
            raise ValueError

    except (TypeError, ValueError):
        return f"参数无效：verify_top_k 必须是整数，收到 {verify_top_k!r}"

    if not 0 <= verify_k <= 10:
        return (
            "参数无效：verify_top_k 必须在 0..10 之间（0 = 不复核），"
            f"收到 {verify_top_k!r}"
        )

    warm_mode = (warm_start or "off").strip().lower()

    if warm_mode not in ("off", "auto"):
        return (
            "参数无效：warm_start 只能是 \"off\" 或 \"auto\"，"
            f"收到 {warm_start!r}"
        )

    if warm_mode == "auto" and not use_theory:
        return (
            "参数无效：warm_start=\"auto\" 需要读取电路参数来算指纹，"
            "但 start_params 已指定起始参数（不会做理论计算）。"
            "请二选一：去掉 start_params，或把 warm_start 设为 \"off\"。"
        )

    # ---------- 6. LLM 配置（safety_only 不需要） ----------
    config = None
    llm_instance = None

    if not safety_only:
        try:
            config_mod = _import_agent_module("agent.config")
            config = config_mod.AgentConfig.from_env()

        except Exception as exc:                                   # noqa: BLE001
            return (
                "无法运行完整整定：LLM 配置不可用。\n"
                f"原因：{type(exc).__name__}: {exc}\n"
                "处理方式（任选其一）：\n"
                f"  1. 在项目根目录 {AGENT_ROOT}（pip 安装时用 ~/.plecs-agent/.env）"
                "放一个 .env，写入 "
                "PLECS_AGENT_API_KEY=...（可参考 .env.example）；\n"
                "  2. 传 safety_only=True —— 该模式不需要 LLM，"
                "可先验证「读写 PI + 短时仿真」这条链路。"
            )

        try:
            llm_mod = _import_agent_module("agent.llm_client")
            llm_instance = llm_mod.LLMClient(
                api_key=config.api_key,
                base_url=config.base_url,
                model=config.model,
                temperature=config.temperature,
                timeout_s=config.llm_timeout_s,
            )

        except Exception as exc:                                   # noqa: BLE001
            return f"LLM 客户端初始化失败：{type(exc).__name__}: {exc}"

    # ---------- 7. 任务 ID、日志与设置 ----------
    tid = engine_mod.new_task_id("v72")
    log_path = os.path.join(TUNE_LOG_DIR, "mcp_tune_pi_%s.log" % tid)

    try:
        log = loop_mod.TranscriptLogger(enabled=False,
                                        file_path=Path(log_path))

    except Exception as exc:                                       # noqa: BLE001
        return f"创建整定日志失败：{type(exc).__name__}: {exc}"

    try:
        settings = engine_mod.TunerSettings(
            project_root=Path(AGENT_ROOT),
            model_name=model_name,
            model_file=model_path,
            ctrl_voltage=ctrl_voltage,
            ctrl_current=ctrl_current,
            runs_dir=Path(RUNS_DIR),
            base_dir=Path(TUNE_BASE_DIR),
            task_id=tid,
            goals=goals,
            initial=initial,
            full_stop_s=float(full_stop_s),
            max_candidates=rounds,
            min_rounds=min(2, rounds),
            max_step_s=None if max_step_s is None else float(max_step_s),
            scoring_stop_s=(
                0.0 if scoring_stop_s is None else float(scoring_stop_s)
            ),
            verify_top_k=verify_k,
            warm_start=warm_mode,
            reload_model=bool(reload_model),
            use_theory=use_theory,
            fc_i_hz=float(fc_i_hz),
            fc_v_hz=float(fc_v_hz),
            vin_v=None,
            theory_components=(
                {"load": load_component.strip()}
                if load_component and load_component.strip() else None
            ),
            op_run_id=None,
            plant=plant_key,
            memory_path=None,
            goal_text=goal_text,
        )

    except Exception as exc:                                       # noqa: BLE001
        log.close()
        return f"整定参数组装失败：{type(exc).__name__}: {exc}"

    # ---------- 8. 执行（真实 PLECS 闭环；stdout 一律改道 stderr） ----------
    started = time.time()
    stack = contextlib.ExitStack()
    summary = None
    safety_result = None
    failure = None

    try:
        with contextlib.redirect_stdout(sys.stderr):
            if llm_instance is not None:
                llm_instance = stack.enter_context(llm_instance)

            # 注入进程内通道：不在 MCP Server 内部再拉起一个 MCP Server
            # run_provider 直接把刚落盘的波形从内存交给引擎，省掉一次回读
            bridge = bridge_mod.PlecsBridge(
                config, model_name, Path(RUNS_DIR),
                log=log, client=_LocalMCPToolClient(),
                run_provider=get_recent_simulation,
            )

            tuner = engine_mod.AutoTuner(settings, config, llm_instance,
                                         log, bridge=bridge)

            if safety_only:
                safety_result = _run_coroutine_blocking(tuner.safety_only())

            else:
                summary = _run_coroutine_blocking(tuner.run())

    except BaseException as exc:                                   # noqa: BLE001
        failure = exc

    finally:
        try:
            stack.close()

        except Exception:                                          # noqa: BLE001
            pass

        try:
            log.close()

        except Exception:                                          # noqa: BLE001
            pass

    elapsed = time.time() - started

    # ---------- 9. 失败时给出可执行的下一步 ----------
    if failure is not None:
        lines = [f"整定未完成：{type(failure).__name__}: {failure}",
                 f"日志：{log_path}",
                 f"用时：{elapsed:.1f} s"]

        if isinstance(failure, bridge_mod.BridgeError):
            lines.append(
                "提示：失败在「重载模型 / 读写 PI / 仿真」阶段。请确认："
                "PLECS 已运行且 1080 端口可连；model_name 与文件内容一致；"
                "ctrl_voltage 与 ctrl_current 元件路径正确（注意路径里是真实换行符）。"
            )

        elif isinstance(failure, params_mod.GuardError):
            lines.append(
                "提示：参数被数值约束拒绝。可先用 plecs_theory_pi 算一组合理初值，"
                "再用 start_params=\"vkp,vki,ikp,iki\" 传入。"
            )

        elif isinstance(failure, engine_mod.TunerError):
            lines.append(
                "提示：引擎主动中止，多为静态安全检查未通过或参数回读不一致，"
                "日志里有逐步记录。"
            )

        else:
            lines.append("提示：未分类异常，详见日志。")

        lines.append("可先传 safety_only=True 缩小问题范围（该模式不消耗 LLM）。")

        return "\n".join(lines)

    # ---------- 10. 成功：结论在前 ----------
    if safety_only:
        return _format_tuning_safety_report(safety_result or {}, elapsed,
                                            log_path, tid, model_name)

    task_dir = Path(TUNE_BASE_DIR) / tid

    # ---------- 11. 落盘（V7.6，可选） ----------
    # 只在完整整定时生效：safety_only 不产生 PI 结论，没有可落盘的东西。
    save_section = ""

    if save_to_file:
        save_section = _tuning_save_section(
            summary or {}, model_name, model_path,
            ctrl_voltage, ctrl_current, save_output_file
        )

    return _format_tuning_report(summary or {}, elapsed, log_path,
                                 str(task_dir / "summary.json"),
                                 str(task_dir / "summary.md"),
                                 save_section=save_section)


# ==================================================
# 5. 启动 MCP Server
# ==================================================

if __name__ == "__main__":
    mcp.run(transport="stdio")
