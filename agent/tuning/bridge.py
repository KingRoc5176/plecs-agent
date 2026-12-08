"""PLECS 侧桥接：MCP 工具调用 + 只读 RPC 辅助（重载模型）。

约定（与 V1~V3.5 保持一致）：
- 参数读写、仿真、波形分析一律走 MCP 工具（get_component /
  set_component_parameters / simulate_model / analyze_waveform）；
- MCP 没有“重载模型”工具，因此 close → load 用 XML-RPC 直连完成，
  且**只做 load/close/get，绝不调用 save**，不写任何模型文件；
- 所有写入都以“回读值”为唯一生效依据，写入返回码不作为证据。
"""

from __future__ import annotations

import ast
import json
import re
import socket
import xmlrpc.client
from pathlib import Path

from ..mcp_client import MCPToolClient

RPC_URL = "http://localhost:1080"

RUN_ID_RE = re.compile(r"(run_\d{8}_\d{6}_[0-9a-f]+)")

KV_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


class BridgeError(RuntimeError):
    """PLECS / MCP 交互失败。"""


def _to_number(text: str):
    """尽量把参数文本转成数值；失败返回原字符串。"""

    raw = text.strip()

    try:
        return float(raw)

    except ValueError:
        return raw


def load_run_payload(path: Path) -> dict:
    """读一份 run JSON，并把波形数组补齐。

    * 旧格式（V7.x 及以前）：time / values 内联在 JSON 里 → 原样返回；
    * 新格式（V8.0）：time / values 在同名 .npz 里 → 读出来合并后再返回。

    只认纯文件名，带目录的 arrays_file 一律忽略并退回同名 .npz，
    避免被改坏的记录把读取引到别的目录。
    """

    path = Path(path)

    with path.open(encoding="utf-8") as handle:
        payload = json.load(handle)

    if isinstance(payload.get("time"), list) and payload["time"]:
        return payload

    arrays_name = payload.get("arrays_file")

    if isinstance(arrays_name, str) and arrays_name \
            and Path(arrays_name).name == arrays_name:
        npz_path = path.parent / arrays_name

    else:
        npz_path = path.with_suffix(".npz")

    import numpy as np                       # 只在需要读 npz 时才导入

    with np.load(str(npz_path), allow_pickle=False) as handle:
        time_array = handle["time"]
        value_array = handle["values"]

    payload["time"] = time_array.tolist()
    payload["values"] = [row.tolist() for row in value_array]

    return payload


def _parse_component(text: str) -> dict:
    """解析 get_component 的返回文本。

    MCP 的 get_component 实际返回 Python 列表字面量，例如
        [['Name', 'Continuous PID\\nController1'], ['kp', '1'], ...]
    这里用 literal_eval 解析成 {参数名: 值}；若格式变化，退回 key = value 解析。
    """

    raw = (text or "").strip()

    if not raw:
        return {}

    try:
        parsed = ast.literal_eval(raw)

    except (ValueError, SyntaxError):
        parsed = None

    if isinstance(parsed, (list, tuple)):
        data = {}

        for item in parsed:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                data[str(item[0])] = _to_number(str(item[1]))

        if data:
            return data

    data = {}

    for line in raw.splitlines():
        match = KV_RE.match(line)

        if match:
            data[match.group(1)] = _to_number(match.group(2))

    return data


class PlecsBridge:
    """一次整定会话使用的 MCP + RPC 通道。"""

    def __init__(self, config, model_name: str, runs_dir: Path,
                 log=None, call_timeout_s: float = 900.0,
                 client=None, run_provider=None) -> None:
        """client 非空时复用调用方已建立的通道（不新建、也不关闭）。

        默认（client=None）保持 V4.x 行为：connect() 自己拉起一个 MCP Server
        子进程。当整定由 MCP Server 内部发起时（plecs_tune_pi），再起子进程
        既慢又会在 stdio 上叠一层，因此改为注入进程内适配器。

        run_provider（V8.0）：可选回调 `run_id -> run dict | None`。
        连续整定时刚落盘的波形还在调用方进程内存里，给了它就不必再读一遍
        磁盘（1 s 仿真实测：JSON 回读 0.89 s / npz 回读 0.12 s）。
        返回 None 时自动退回读文件；persist="none" 且没有 run_provider
        时会明确报错，不会假装成功。
        """

        self._config = config
        self._model = model_name
        self._runs_dir = Path(runs_dir)
        self._log = log
        self._call_timeout = call_timeout_s
        self._client = None
        self._external_client = client
        self._owns_client = client is None
        self._run_provider = run_provider

    # --------------------------------------------------
    # 生命周期
    # --------------------------------------------------

    async def connect(self) -> None:
        if self._external_client is not None:
            self._client = self._external_client
            self._info("复用调用方已建立的 MCP 通道：%d 个工具 → %s"
                       % (len(self._client.tool_names),
                          ", ".join(self._client.tool_names)))
            return

        client = MCPToolClient(self._config.server_path,
                               call_timeout_s=self._call_timeout)
        self._client = await client.__aenter__()
        self._info("已连接 MCP：%d 个工具 → %s"
                   % (len(self._client.tool_names),
                      ", ".join(self._client.tool_names)))

    async def close(self) -> None:
        if not self._owns_client:
            # 外部注入的通道由调用方负责关闭，这里只解除引用
            self._client = None
            self._info("保留调用方的 MCP 通道（不由本会话关闭）")
            return

        if self._client is not None:
            await self._client.close()
            self._client = None

    def _info(self, text: str) -> None:
        if self._log is not None:
            self._log.info(text)

    async def call(self, tool: str, arguments: dict) -> str:
        if self._client is None:
            raise BridgeError("MCP 会话未建立。")

        self._info("    [MCP] %s(%s)"
                   % (tool, json.dumps(arguments, ensure_ascii=False)))

        text = await self._client.call_tool(tool, arguments)

        if text.startswith("[工具返回错误]"):
            raise BridgeError("%s 失败：%s" % (tool, text[:600]))

        return text

    # --------------------------------------------------
    # 参数读取 / 写入
    # --------------------------------------------------

    async def get_component(self, path: str) -> dict:
        text = await self.call("get_component", {"component_path": path})
        data = _parse_component(text)

        if not data:
            raise BridgeError("%s 的 get_component 输出无法解析：%r"
                              % (path, text[:300]))

        return data

    async def read_pi(self, path: str) -> dict:
        """读取一个 Continuous PID 的关键参数（含限幅/抗饱和状态）。"""

        data = await self.get_component(path)
        out = {}

        for key in ("kp", "ki", "kd", "kf", "up_limit", "low_limit",
                    "aw_method", "kbc", "ex_sat", "sat_lim"):
            if key in data:
                out[key] = data[key]

        for key in ("kp", "ki", "kd"):
            if key not in out:
                raise BridgeError("%s 缺少参数 %s（返回：%r）"
                                  % (path, key, data))

        return out

    async def write_pi(self, path: str, kp: float, ki: float,
                       kd: float = 0.0) -> dict:
        """写入 Kp/Ki/Kd 并回读校验。"""

        text = await self.call("set_component_parameters", {
            "component_path": path,
            "parameters": {"kp": kp, "ki": ki, "kd": kd},
        })

        readback = await self.read_pi(path)
        ok = True

        for key, target in (("kp", kp), ("ki", ki), ("kd", kd)):
            got = float(readback[key])

            if abs(got - target) > 1e-6 * max(1.0, abs(target)):
                ok = False

        return {
            "requested": {"kp": kp, "ki": ki, "kd": kd},
            "readback": {k: readback[k] for k in ("kp", "ki", "kd")},
            "verified": ok,
            "raw": text[:800],
        }

    # --------------------------------------------------
    # 仿真与分析
    # --------------------------------------------------

    async def simulate(self, stop_time_s: float | None = None,
                       max_step_s: float | None = None,
                       persist: str | None = None) -> dict:
        """跑一次仿真，返回 {run_id, path, run, source}。

        persist：转发给 simulate_model 的落盘模式（None = 由工具默认决定）。
                  "none" 时不会有 run 文件，此时必须能从 run_provider 取到波形。
        """

        args: dict = {"model_name": self._model}

        if stop_time_s is not None:
            args["stop_time_s"] = float(stop_time_s)
        if max_step_s is not None:
            args["max_step_s"] = float(max_step_s)
        if persist is not None:
            args["persist"] = str(persist)

        text = await self.call("simulate_model", args)
        match = RUN_ID_RE.search(text)

        if not match:
            raise BridgeError("simulate_model 输出中没有 run_id：%r" % text[:400])

        run_id = match.group(1)

        # 1) 优先取调用方内存里的同一份波形（零拷贝、零磁盘 I/O）
        run = None
        source = None
        provider_error = None

        if self._run_provider is not None:

            try:
                run = self._run_provider(run_id)

            except Exception as exc:                               # noqa: BLE001
                provider_error = "%s: %s" % (type(exc).__name__, exc)

        if run is not None:
            source = "memory"

        # 2) 内存里没有就读文件（与 V7.x 行为一致）
        path = self._runs_dir / (run_id + ".json")

        if run is None:

            if not path.is_file():
                detail = ("内存取用失败：%s；" % provider_error) \
                    if provider_error else ""

                raise BridgeError(
                    "拿不到 run %s 的波形：%s文件不存在（%s）。"
                    "若用了 persist=\"none\"，必须同时注入 run_provider。"
                    % (run_id, detail, path)
                )

            with_path = self._runs_dir / (run_id + ".json")

            run = load_run_payload(with_path)
            source = "disk"

        return {"run_id": run_id, "path": str(path), "run": run,
                "source": source, "raw": text[:600]}

    async def analyze(self, channel_index: int,
                      steady_window_s: float = 0.002) -> dict:
        text = await self.call("analyze_waveform", {
            "channel_index": channel_index,
            "steady_window_s": steady_window_s,
        })

        return {"channel_index": channel_index, "text": text}


    # --------------------------------------------------
    # 重载（RPC 直连：只 close / load / get）
    # --------------------------------------------------

    def reload_model(self, model_file: str) -> dict:
        """close → load → get 校验；close 失败立即停止。"""

        socket.setdefaulttimeout(120)
        proxy = xmlrpc.client.ServerProxy(RPC_URL, allow_none=True)
        steps: list = []

        try:
            rc = proxy.plecs.close(self._model)
            steps.append("plecs.close(%s) 返回 %r" % (self._model, rc))

        except xmlrpc.client.Fault as exc:
            steps.append("plecs.close 失败：%s" % exc.faultString)
            return {"ok": False, "steps": steps,
                    "reason": "close 失败，停止（不继续 load，避免状态不明）"}

        except Exception as exc:                                   # noqa: BLE001
            steps.append("plecs.close 异常：%r" % (exc,))
            return {"ok": False, "steps": steps, "reason": "close 异常，停止"}

        try:
            rc = proxy.plecs.load(model_file)
            steps.append("plecs.load(%s) 返回 %r" % (model_file, rc))

        except xmlrpc.client.Fault as exc:
            steps.append("plecs.load 失败：%s" % exc.faultString)
            return {"ok": False, "steps": steps, "reason": "load 失败"}

        except Exception as exc:                                   # noqa: BLE001
            steps.append("plecs.load 异常：%r" % (exc,))
            return {"ok": False, "steps": steps, "reason": "load 异常"}

        try:
            root = proxy.plecs.get(self._model)
        except Exception as exc:                                   # noqa: BLE001
            steps.append("加载后 get 模型根失败：%r" % (exc,))
            return {"ok": False, "steps": steps, "reason": "加载后无法读取模型"}

        params = {}

        for item in root:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                params[item[0]] = item[1]

        steps.append("加载后模型根可读：Name=%s, TimeSpan=%s, MaxStep=%s"
                     % (params.get("Name"), params.get("TimeSpan"),
                        params.get("MaxStep")))

        if params.get("Name") != self._model:
            return {"ok": False, "steps": steps,
                    "reason": "模型名不符：%r" % params.get("Name")}

        return {"ok": True, "steps": steps, "model_params": params}

    def model_root_params(self) -> dict:
        """只读：模型根参数（TimeSpan/MaxStep 等），用于记录实验条件。"""

        socket.setdefaulttimeout(120)
        proxy = xmlrpc.client.ServerProxy(RPC_URL, allow_none=True)
        params = {}

        for item in proxy.plecs.get(self._model):
            if isinstance(item, (list, tuple)) and len(item) == 2:
                params[item[0]] = item[1]

        return params

        return text
