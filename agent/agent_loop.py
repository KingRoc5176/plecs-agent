"""PLECS Agent 主循环：LLM ↔ MCP 工具多轮协作。

不预设任何调用顺序，只提供：
- 工具 schema 自动注入
- 工具调用执行与结果回填
- 迭代次数 / 工具调用次数 / 单工具次数三重上限
- 全过程日志与运行记录落盘
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .config import AgentConfig, mask_secret
from .llm_client import LLMClient, LLMError
from .mcp_client import MCPToolClient, MCPToolError


SYSTEM_PROMPT = """你是 PLECS Agent，一个通过 MCP 工具操作真实 PLECS 仿真的助手。

工作原则：
1. 只能调用本轮提供的工具。不要臆造工具名、参数或返回值。
2. 工具返回的所有数值必须原样引用；不得改写、换算或凭印象估算。
3. 需要多步才能回答时，自行决定步骤并在每次工具返回后判断下一步；
   信息已足够时立即给出最终回答，不要重复调用相同工具。
4. 工具返回错误时，先判断能否通过修正参数解决；同一目的最多尝试两次。
5. 修改参数只能使用 set_component_parameters，且只能改用户明确点名的元件与参数；
   你没有写文件、保存或覆盖 PLECS 模型的工具，也不要声称做过这些操作。
   工具返回的"回读校验"结果才是判断是否生效的唯一依据，不要把"写入返回 0"当成已生效。
6. 若现有工具不足以得出结论（例如缺少专门的稳态判别能力），
   必须明确标注"未验证"或说明你使用的近似判据与依据，不得声称已验证。
7. 最终回答使用中文，结构清晰：先给结论，再列关键数值，最后列出数据来源
   （模型名、run_id、分析区间等）与仍存在的不确定性。
8. 工具没有给出物理单位或信号名称时，不要擅自补单位，也不要断言该通道
   就是某个物理量；如需推断，必须说明推断依据与不确定性。
9. 未取得的数据就写“未获取”或“未验证”，不要用估算值冒充实测值。
10. 不要擅自调参。仅在用户明确要求“整定 / 调 PI / 让系统达标”时才使用
    plecs_tune_pi，并且必须：
      a) 先用 plecs_inspect_schematic 或 get_component 确认电压环与电流环
         两个 PID 的真实元件路径，不要凭印象拼路径；
      b) 用户没给明确目标时，先问清 v_ref / 超调上限 / 稳态误差上限，
         不要自己编目标；
      c) 如实转述工具返回的“结论”“最终参数”“检查项”原文，说明它们来自
         真实仿真；plecs_theory_pi 只给公式初值，不得说成“已整定/已验证”。
    除此之外，不得自行搜索、试凑或批量扫描 PI 参数；只有用户给出明确数值时
    才用 set_component_parameters 写入，写完必须回读确认并报告前后对比。"""



class AgentError(RuntimeError):
    """Agent 层错误（配置/连接/循环中断）。"""


@dataclass
class ToolCallRecord:
    """一次工具调用的完整记录。"""

    step: int
    name: str
    arguments: dict
    result_text: str
    ok: bool
    duration_s: float
    error: str | None = None

    def brief(self, limit: int = 600) -> str:
        text = self.result_text.replace("\n", " | ")

        if len(text) > limit:
            text = text[:limit] + " …(截断)"

        status = "OK" if self.ok else "ERR"

        return (
            f"[{status}] {self.name}({json.dumps(self.arguments, ensure_ascii=False)}) "
            f"{self.duration_s:.2f}s → {text}"
        )


@dataclass
class AgentResult:
    """一次 Agent 运行的结果。"""

    task: str
    final_answer: str
    stop_reason: str
    iterations: int
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    transcript_path: Path | None = None
    messages: list[dict] = field(default_factory=list)


class TranscriptLogger:
    """控制台 + UTF-8 文件双写日志。"""

    def __init__(
        self,
        enabled: bool = True,
        file_path: Path | None = None
    ) -> None:

        self.enabled = enabled
        self.file_path = None
        self._handle = None

        if file_path is not None:

            try:
                Path(file_path).parent.mkdir(parents=True, exist_ok=True)

                self._handle = open(
                    file_path, "w", encoding="utf-8", newline="\n"
                )

                self.file_path = Path(file_path)

            except OSError:
                self._handle = None

    def info(self, text: str) -> None:
        if self.enabled:
            print(text, flush=True)

        if self._handle is not None:
            self._handle.write(text + "\n")
            self._handle.flush()

    def rule(self, title: str = "") -> None:
        line = "=" * 72

        if title:
            self.info(f"{line}\n{title}\n{line}")
        else:
            self.info(line)

    def close(self) -> None:
        if self._handle is not None:
            try:
                self._handle.close()

            except OSError:
                pass

            finally:
                self._handle = None


class PlecsAgent:
    """把 LLM、MCP 连接与安全上限组合成一次可运行的 Agent。"""

    def __init__(
        self,
        config: AgentConfig,
        llm: LLMClient,
        tools: MCPToolClient,
        logger: TranscriptLogger | None = None
    ) -> None:

        self._config = config
        self._llm = llm
        self._tools = tools
        self._log = logger or TranscriptLogger()

        self._messages: list[dict] = []
        self._records: list[ToolCallRecord] = []
        self._per_tool_count: dict[str, int] = {}
        self._started_at = datetime.now()

    # --------------------------------------------------
    # 公共入口
    # --------------------------------------------------

    def run(self, task: str) -> AgentResult:
        """同步执行一次任务（内部按需驱动异步工具调用）。"""

        import asyncio

        return asyncio.run(self.arun(task))

    async def arun(self, task: str) -> AgentResult:
        """执行一次任务。"""

        if not task or not task.strip():
            raise AgentError("任务描述为空。")

        task = task.strip()

        tools_schema = self._tools.to_openai_tools()

        self._messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": task}
        ]

        self._log.rule("Agent 任务")
        self._log.info(task)
        self._log.rule()
        self._log.info(self._tools.describe_tools())
        self._log.rule()

        iterations = 0
        stop_reason = "unknown"
        final_answer = ""

        while iterations < self._config.max_iterations:

            iterations += 1

            if not self._budget_available():
                self._log.info("[预算] 工具调用次数已达上限，转入总结。")
                stop_reason = "max_tool_calls"
                final_answer = self._final_summary()
                break

            self._log.info(f"\n—— 第 {iterations} 轮：请求 LLM ——")

            try:
                message = self._llm.chat(self._messages, tools=tools_schema)

            except LLMError as exc:
                self._log.info(f"[LLM 失败] {exc}")
                stop_reason = "llm_error"
                final_answer = f"LLM 调用失败，任务未完成：{exc}"
                break

            content = (message.get("content") or "").strip()
            tool_calls = message.get("tool_calls") or []

            usage = message.get("_usage") or {}

            if usage:
                self._log.info(
                    "[用量] prompt_tokens={} completion_tokens={}".format(
                        usage.get("prompt_tokens"),
                        usage.get("completion_tokens")
                    )
                )

            assistant_message: dict = {"role": "assistant", "content": content}

            if tool_calls:
                assistant_message["tool_calls"] = tool_calls

            self._messages.append(assistant_message)

            if not tool_calls:
                self._log.info("[LLM 输出] 无工具调用，任务结束。")
                stop_reason = "completed"
                final_answer = content
                break

            if content:
                self._log.info(f"[LLM 说明] {content}")

            for call in tool_calls:
                await self._handle_tool_call(iterations, call)

        else:
            stop_reason = "max_iterations"
            self._log.info("[预算] 达到最大迭代轮数，转入总结。")
            final_answer = self._final_summary()

        transcript_path = self._save_transcript(task, final_answer, stop_reason)

        return AgentResult(
            task=task,
            final_answer=final_answer,
            stop_reason=stop_reason,
            iterations=iterations,
            tool_calls=list(self._records),
            transcript_path=transcript_path,
            messages=list(self._messages)
        )


    # --------------------------------------------------
    # 内部：预算与工具调用
    # --------------------------------------------------

    def _budget_available(self) -> bool:
        return len(self._records) < self._config.max_tool_calls

    async def _handle_tool_call(self, step: int, call: dict) -> None:
        """执行单个 tool_call 并把结果回填到对话。"""

        call_id = str(call.get("id") or "")
        function = call.get("function") or {}
        name = str(function.get("name") or "")
        raw_args = function.get("arguments")

        arguments: dict = {}
        parse_error: str | None = None

        if isinstance(raw_args, dict):
            arguments = raw_args

        elif isinstance(raw_args, str) and raw_args.strip():
            try:
                parsed = json.loads(raw_args)

            except json.JSONDecodeError as exc:
                parse_error = f"参数不是合法 JSON：{exc}"

            else:
                if isinstance(parsed, dict):
                    arguments = parsed
                else:
                    parse_error = "参数必须是 JSON 对象。"

        # ---- 前置校验：不产生副作用，只把原因回填给 LLM ----
        refusal = self._refusal_reason(name)

        if refusal is not None:
            self._log.info(f"[拒绝] {name}: {refusal}")
            self._append_tool_message(call_id, name, f"[未执行] {refusal}")
            return

        if parse_error is not None:
            self._log.info(f"[拒绝] {name}: {parse_error}")
            self._append_tool_message(call_id, name, f"[未执行] {parse_error}")
            return

        self._log.info(
            f"[工具] {name}({json.dumps(arguments, ensure_ascii=False)})"
        )

        started = time.perf_counter()

        try:
            result_text = await self._tools.call_tool(name, arguments)
            ok = True
            error = None

        except MCPToolError as exc:
            result_text = f"[工具调用失败] {exc}"
            ok = False
            error = str(exc)

        duration = time.perf_counter() - started

        record = ToolCallRecord(
            step=step,
            name=name,
            arguments=arguments,
            result_text=result_text,
            ok=ok,
            duration_s=duration,
            error=error
        )

        self._records.append(record)
        self._per_tool_count[name] = self._per_tool_count.get(name, 0) + 1

        self._log.info(f"[结果] {duration:.2f}s，{len(result_text)} 字符")
        self._log.info(self._indent(result_text))

        self._append_tool_message(call_id, name, result_text)

    def _refusal_reason(self, name: str) -> str | None:
        """本地安全闸门：工具白名单 + 调用次数上限。"""

        if not name:
            return "工具名为空。"

        if name not in self._tools.tool_names:
            return (
                "工具不存在或未授权。本轮可用工具："
                + ", ".join(self._tools.tool_names)
            )

        used = self._per_tool_count.get(name, 0)

        if used >= self._config.max_calls_per_tool:
            return (
                "同一工具调用次数已达上限"
                f"（{name} 最多 {self._config.max_calls_per_tool} 次），"
                "请改用已有结果作答。"
            )

        if len(self._records) >= self._config.max_tool_calls:
            return (
                "本轮工具调用总数已达上限"
                f"（{self._config.max_tool_calls} 次），请改用已有结果作答。"
            )

        return None

    def _append_tool_message(
        self, call_id: str, name: str, text: str
    ) -> None:
        """把工具结果写入对话（超长时截断）。"""

        limit = self._config.tool_result_max_chars

        if len(text) > limit:
            text = (
                text[:limit]
                + f"\n…(工具结果已截断：原始 {len(text)} 字符，"
                f"上限 {limit} 字符)"
            )

        self._messages.append({
            "role": "tool",
            "tool_call_id": call_id,
            "name": name,
            "content": text
        })

    @staticmethod
    def _indent(text: str, limit: int = 1200) -> str:
        """控制台摘要：只显示开头部分。"""

        if len(text) > limit:
            text = text[:limit] + " …(控制台显示已截断)"

        return "\n".join("    " + line for line in text.splitlines())

    # --------------------------------------------------
    # 内部：收尾与留痕
    # --------------------------------------------------

    def _final_summary(self) -> str:
        """预算用尽时，让 LLM 不再调工具、只做总结。"""

        note = {
            "role": "user",
            "content": (
                "本轮工具调用预算已用完。请仅基于以上已获得的工具结果"
                "给出最终中文回答；对任何未取得的数据必须明确说明“未获取”，"
                "不要再请求调用工具。"
            )
        }

        try:
            message = self._llm.chat(self._messages + [note], tools=None)

        except LLMError as exc:
            self._log.info(f"[LLM 失败] 总结阶段：{exc}")

            detail = "\n".join(
                "  " + record.brief(200) for record in self._records
            ) or "  （无工具调用记录）"

            return f"（总结失败：{exc}）\n已完成的工具调用：\n{detail}"

        text = (message.get("content") or "").strip()

        self._messages.append({"role": "assistant", "content": text})

        return text or "（LLM 未返回总结文本）"

    def _save_transcript(
        self, task: str, final_answer: str, stop_reason: str
    ) -> Path | None:
        """把本次运行记录写成 JSON；失败只告警，不影响回答。"""

        if not self._config.save_transcript:
            return None

        payload = {
            "task": task,
            "stop_reason": stop_reason,
            "started_at": self._started_at.isoformat(timespec="seconds"),
            "finished_at": datetime.now().isoformat(timespec="seconds"),
            "llm": {
                "model": self._llm.model,
                "endpoint": self._llm.endpoint,
                "api_key": mask_secret(self._config.api_key)
            },
            "limits": {
                "max_iterations": self._config.max_iterations,
                "max_tool_calls": self._config.max_tool_calls,
                "max_calls_per_tool": self._config.max_calls_per_tool
            },
            "mcp": {
                "server": str(self._config.server_path),
                "tools": self._tools.tool_names
            },
            "tool_calls": [
                {
                    "step": record.step,
                    "name": record.name,
                    "arguments": record.arguments,
                    "ok": record.ok,
                    "duration_s": round(record.duration_s, 3),
                    "error": record.error,
                    "result_text": record.result_text
                }
                for record in self._records
            ],
            "final_answer": final_answer,
            "messages": self._messages
        }

        stamp = self._started_at.strftime("%Y%m%d_%H%M%S")
        target = Path(self._config.log_dir) / f"agent_run_{stamp}.json"

        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8"
            )

        except OSError as exc:
            self._log.info(f"[警告] 运行记录写入失败：{exc}")
            return None

        return target
