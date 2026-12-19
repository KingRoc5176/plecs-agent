"""PLECS Agent 运行配置。

所有密钥与端点一律来自环境变量（或项目根目录的 .env 文件），
代码中不保存任何密钥，也不打印密钥全文。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_SERVER_PATH = PROJECT_ROOT / "server" / "mcp_server.py"

DEFAULT_LOG_DIR = PROJECT_ROOT / "agent" / "logs"

DEFAULT_BASE_URL = "https://api.deepseek.com"

DEFAULT_MODEL = "deepseek-chat"

# 依次尝试的环境变量名（第一个非空者生效）
API_KEY_ENV_NAMES = (
    "PLECS_AGENT_API_KEY",
    "DEEPSEEK_API_KEY",
    "OPENAI_API_KEY",
)


class ConfigError(RuntimeError):
    """配置缺失或取值非法。"""


# 上一次加载时的 (文件路径, mtime)：用来判断文件是否被改过 / 换了文件
_DOTENV_STATE: dict = {}


def _dotenv_candidates() -> list:
    """按优先级列出 .env 的候选位置。

    1. `PLECS_AGENT_ENV_FILE` 显式指定（队友想把 key 放在任意位置时用）；
    2. 项目根目录（git clone 方式，与以前一致）；
    3. 当前工作目录（在别的目录启动 MCP 客户端时也能认）；
    4. `~/.plecs-agent/.env`（pip 安装后 PROJECT_ROOT 是 site-packages，
       那里不会有 .env，用户主目录是唯一合理的位置）。
    """

    candidates = []

    explicit = os.environ.get("PLECS_AGENT_ENV_FILE", "").strip()

    if explicit:
        candidates.append(Path(explicit).expanduser())

    candidates.append(PROJECT_ROOT / ".env")
    candidates.append(Path.cwd() / ".env")
    candidates.append(Path.home() / ".plecs-agent" / ".env")

    return candidates


def _load_dotenv_if_present() -> None:
    """存在 .env 时加载（候选位置见 `_dotenv_candidates`，取第一个存在的）。

    默认不覆盖已有环境变量（系统环境优先）。但 .env **文件内容变化**时
    会用新值覆盖一次——否则 `override=False` 会让进程里第一次读到的旧值
    一直生效，出现「改了 .env 却怎么都不生效、必须重启进程」的坑。
    """

    env_file = next(
        (path for path in _dotenv_candidates() if path.is_file()), None
    )

    if env_file is None:
        return

    try:
        from dotenv import load_dotenv

    except ImportError:
        return

    try:
        stamp = env_file.stat().st_mtime_ns

    except OSError:
        stamp = None

    previous = _DOTENV_STATE.get("mtime")
    same_file = _DOTENV_STATE.get("file") == str(env_file)
    changed = (stamp is not None and previous is not None
               and same_file and stamp != previous)

    load_dotenv(env_file, override=changed)
    _DOTENV_STATE["mtime"] = stamp
    _DOTENV_STATE["file"] = str(env_file)


def _env_str(name: str, default: str) -> str:
    raw = os.environ.get(name)

    if raw is None or not raw.strip():
        return default

    return raw.strip()


def _env_path(name: str, default: Path) -> Path:
    """读路径类环境变量；**相对路径按项目根解析**，不依赖进程 cwd。

    为什么需要它：.env 里写成 `server/mcp_server.py` 这种相对路径时，
    若进程 cwd 不是项目根（MCP 客户端常以别处为 cwd 启动 server），
    原来的 `Path(value)` 会解析成不存在的路径，报「MCP Server 文件不存在」。
    绝对路径照原样使用，行为不变。
    """

    raw = os.environ.get(name)

    if raw is None or not raw.strip():
        return default

    path = Path(raw.strip())

    return path if path.is_absolute() else (PROJECT_ROOT / path)


def _env_int(name: str, default: int, minimum: int) -> int:
    raw = os.environ.get(name)

    if raw is None or not raw.strip():
        return default

    try:
        value = int(raw.strip())

    except ValueError as exc:
        raise ConfigError(
            f"{name} 必须是整数，当前值：{raw!r}"
        ) from exc

    if value < minimum:
        raise ConfigError(
            f"{name} 不能小于 {minimum}，当前值：{value}"
        )

    return value


def _env_float(name: str, default: float, minimum: float) -> float:
    raw = os.environ.get(name)

    if raw is None or not raw.strip():
        return default

    try:
        value = float(raw.strip())

    except ValueError as exc:
        raise ConfigError(
            f"{name} 必须是数值，当前值：{raw!r}"
        ) from exc

    if value < minimum:
        raise ConfigError(
            f"{name} 不能小于 {minimum}，当前值：{value}"
        )

    return value


def _resolve_api_key() -> tuple[str, str]:
    """返回 (api_key, 来源环境变量名)。"""

    for name in API_KEY_ENV_NAMES:

        raw = os.environ.get(name)

        if raw and raw.strip():
            return raw.strip(), name

    raise ConfigError(
        "未找到 LLM API Key。请设置环境变量 "
        + " / ".join(API_KEY_ENV_NAMES)
        + "（也可写入项目根目录 .env 文件）。"
    )


def mask_secret(secret: str) -> str:
    """只暴露尾部 4 位，用于日志。"""

    if not secret:
        return "<empty>"

    if len(secret) <= 4:
        return "*" * len(secret)

    return "*" * (len(secret) - 4) + secret[-4:]


@dataclass
class AgentConfig:
    """一次 Agent 运行的全部可调参数。"""

    # ---- LLM ----
    api_key: str
    api_key_source: str
    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL
    temperature: float = 0.0
    llm_timeout_s: float = 180.0

    # ---- MCP Server ----
    server_path: Path = DEFAULT_SERVER_PATH
    server_ready_timeout_s: float = 60.0

    # ---- 循环与安全上限 ----
    max_iterations: int = 8
    max_tool_calls: int = 16
    max_calls_per_tool: int = 3
    tool_result_max_chars: int = 8000

    # ---- 日志 ----
    log_dir: Path = DEFAULT_LOG_DIR
    save_transcript: bool = True

    extra_env: dict = field(default_factory=dict)

    @classmethod
    def from_env(cls, require_api_key: bool = True) -> "AgentConfig":
        """从环境变量构造配置。

        require_api_key=False：只连 MCP、不调 LLM 的场景（`--list-tools`、
        `python -m agent.doctor`）用——没有 key 时给空串而不是直接报错。
        """

        _load_dotenv_if_present()

        try:
            api_key, api_key_source = _resolve_api_key()

        except ConfigError:

            if require_api_key:
                raise

            api_key, api_key_source = "", "未配置"

        server_path = _env_path("PLECS_AGENT_SERVER_PATH", DEFAULT_SERVER_PATH)

        if not server_path.is_file():
            raise ConfigError(
                f"MCP Server 文件不存在：{server_path}"
            )

        return cls(
            api_key=api_key,
            api_key_source=api_key_source,
            base_url=_env_str("PLECS_AGENT_BASE_URL", DEFAULT_BASE_URL),
            model=_env_str("PLECS_AGENT_MODEL", DEFAULT_MODEL),
            temperature=_env_float(
                "PLECS_AGENT_TEMPERATURE", 0.0, 0.0
            ),
            llm_timeout_s=_env_float(
                "PLECS_AGENT_LLM_TIMEOUT_S", 180.0, 1.0
            ),
            server_path=server_path,
            server_ready_timeout_s=_env_float(
                "PLECS_AGENT_SERVER_TIMEOUT_S", 60.0, 1.0
            ),
            max_iterations=_env_int(
                "PLECS_AGENT_MAX_ITERATIONS", 8, 1
            ),
            max_tool_calls=_env_int(
                "PLECS_AGENT_MAX_TOOL_CALLS", 16, 1
            ),
            max_calls_per_tool=_env_int(
                "PLECS_AGENT_MAX_CALLS_PER_TOOL", 3, 1
            ),
            tool_result_max_chars=_env_int(
                "PLECS_AGENT_TOOL_RESULT_MAX_CHARS", 8000, 200
            ),
            log_dir=_env_path("PLECS_AGENT_LOG_DIR", DEFAULT_LOG_DIR),
            save_transcript=(
                _env_str("PLECS_AGENT_SAVE_TRANSCRIPT", "1") != "0"
            ),
        )

    def describe(self) -> str:
        """用于启动日志的安全摘要（不含密钥）。"""

        return (
            f"LLM      : {self.model} @ {self.base_url}\n"
            f"API Key  : {mask_secret(self.api_key)}"
            f"（来自 {self.api_key_source}）\n"
            f"MCP      : {self.server_path}\n"
            f"上限      : 迭代 {self.max_iterations} 轮 / "
            f"工具调用 {self.max_tool_calls} 次 / "
            f"单工具 {self.max_calls_per_tool} 次"
        )
