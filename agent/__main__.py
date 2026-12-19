"""命令行入口。

用法：
    python -m agent "加载双向DCDC模型并运行仿真，分析输出电压与纹波"
    python -m agent --list-tools
    python -m agent --check-llm
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path

from .agent_loop import AgentError, PlecsAgent, TranscriptLogger
from .config import AgentConfig, ConfigError
from .llm_client import LLMClient, LLMError
from .mcp_client import MCPToolClient, MCPToolError


EXIT_OK = 0
EXIT_CONFIG = 2
EXIT_MCP = 3
EXIT_LLM = 4
EXIT_INCOMPLETE = 5


def _safe_console() -> None:
    """Windows 控制台代码页可能不兼容中文，尽量切到 UTF-8。"""

    for stream in (sys.stdout, sys.stderr):

        try:
            stream.reconfigure(encoding="utf-8", errors="replace")

        except Exception:
            pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m agent",
        description="PLECS Agent V1：自然语言 → MCP 工具 → PLECS 仿真分析"
    )

    parser.add_argument(
        "task",
        nargs="?",
        help="自然语言任务描述；省略时进入交互输入"
    )

    parser.add_argument(
        "--list-tools",
        action="store_true",
        help="只连接 MCP Server 并打印工具清单与 schema，不调用 LLM"
    )

    parser.add_argument(
        "--check-llm",
        action="store_true",
        help="只验证 LLM 连通性与配置，不连接 MCP Server"
    )

    parser.add_argument(
        "--show-transcript",
        action="store_true",
        help="结束时打印对话消息条数等运行摘要"
    )

    parser.add_argument(
        "--no-log-file",
        action="store_true",
        help="不写 UTF-8 控制台日志文件（默认写入 agent/logs）"
    )

    parser.add_argument(
        "--model",
        default=None,
        help="覆盖 PLECS_AGENT_MODEL"
    )

    parser.add_argument(
        "--max-iterations",
        type=int,
        default=None,
        help="覆盖 PLECS_AGENT_MAX_ITERATIONS"
    )

    return parser


async def run_list_tools(config: AgentConfig, log: TranscriptLogger) -> int:
    """打印工具清单（含完整 JSON schema）。"""

    try:
        async with MCPToolClient(config.server_path) as tools:
            log.rule("MCP 工具清单")
            log.info(tools.describe_tools())
            log.rule("inputSchema 原始定义")

            for tool in tools.raw_tools:
                schema = getattr(tool, "inputSchema", None) or {}

                log.info(
                    f"\n### {tool.name}\n"
                    + json.dumps(schema, ensure_ascii=False, indent=2)
                )

            log.rule("OpenAI function calling 转换结果")
            log.info(
                json.dumps(
                    tools.to_openai_tools(), ensure_ascii=False, indent=2
                )
            )

    except MCPToolError as exc:
        log.info(f"[MCP 错误] {exc}")
        return EXIT_MCP

    return EXIT_OK


def run_check_llm(config: AgentConfig, log: TranscriptLogger) -> int:
    """验证 LLM 配置与连通性。"""

    log.rule("LLM 配置")
    log.info(config.describe())

    try:
        with LLMClient(
            api_key=config.api_key,
            base_url=config.base_url,
            model=config.model,
            temperature=config.temperature,
            timeout_s=config.llm_timeout_s
        ) as llm:

            log.rule("发送测试请求")
            log.info(f"endpoint = {llm.endpoint}")

            message = llm.chat([
                {"role": "system", "content": "你是一个测试助手，只回答一个词。"},
                {"role": "user", "content": "请只回复：OK"}
            ])

            log.info("回复：" + (message.get("content") or "<空>").strip())
            log.info("用量：" + json.dumps(message.get("_usage") or {}, ensure_ascii=False))

    except LLMError as exc:
        log.info(f"[LLM 错误] {exc}")
        return EXIT_LLM

    return EXIT_OK


async def run_task(config: AgentConfig, task: str, log: TranscriptLogger,
                   show_transcript: bool) -> int:
    """连接 MCP 并执行一次自然语言任务。"""

    log.rule("启动信息")
    log.info(config.describe())

    try:
        async with MCPToolClient(config.server_path) as tools:

            with LLMClient(
                api_key=config.api_key,
                base_url=config.base_url,
                model=config.model,
                temperature=config.temperature,
                timeout_s=config.llm_timeout_s
            ) as llm:

                agent = PlecsAgent(config, llm, tools, logger=log)

                try:
                    result = await agent.arun(task)

                except AgentError as exc:
                    log.info(f"[Agent 错误] {exc}")
                    return EXIT_INCOMPLETE

    except MCPToolError as exc:
        log.info(f"[MCP 错误] {exc}")
        return EXIT_MCP

    log.rule("最终回答")
    log.info(result.final_answer)
    log.rule("运行摘要")
    log.info(f"结束原因  : {result.stop_reason}")
    log.info(f"LLM 轮数  : {result.iterations}")
    log.info(f"工具调用  : {len(result.tool_calls)} 次")

    for index, record in enumerate(result.tool_calls, 1):
        log.info(f"  {index}. {record.brief(160)}")

    if result.transcript_path is not None:
        log.info(f"运行记录  : {result.transcript_path}")

    if show_transcript:
        log.info(f"消息条数  : {len(result.messages)}")

    return EXIT_OK if result.stop_reason == "completed" else EXIT_INCOMPLETE


async def async_main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        # --list-tools 只连 MCP 不调 LLM，缺 API Key 不该拦住它
        config = AgentConfig.from_env(require_api_key=not args.list_tools)

    except ConfigError as exc:
        TranscriptLogger().info(f"[配置错误] {exc}")
        return EXIT_CONFIG

    if args.model:
        config.model = args.model

    if args.max_iterations is not None:
        config.max_iterations = max(1, args.max_iterations)

    log_path = None

    if not args.no_log_file:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        log_path = Path(config.log_dir) / f"agent_console_{stamp}.log"

    log = TranscriptLogger(file_path=log_path)

    try:
        if args.list_tools:
            return await run_list_tools(config, log)

        if args.check_llm:
            return run_check_llm(config, log)

        task = args.task

        if not task:
            log.info("请输入自然语言仿真任务（直接回车放弃）：")

            try:
                task = input("> ").strip()

            except (EOFError, KeyboardInterrupt):
                task = ""

        if not task:
            log.info("未提供任务，退出。")
            return EXIT_CONFIG

        return await run_task(config, task, log, args.show_transcript)

    finally:
        if log.file_path is not None:
            log.info(f"\n[日志文件] {log.file_path}")

        log.close()


def main() -> int:
    _safe_console()

    try:
        return asyncio.run(async_main())

    except KeyboardInterrupt:
        print("\n[中止] 用户中断。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
