"""最小 OpenAI 兼容 Chat Completions 客户端（基于 httpx，无额外依赖）。

只实现 Agent 需要的部分：
- 传入 messages + tools（function calling schema）
- 返回 assistant 消息字典（可能包含 tool_calls）
- 对网络错误 / HTTP 错误 / 结构异常分类抛出 LLMError
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx


class LLMError(RuntimeError):
    """LLM 调用失败（网络、HTTP、响应结构、超时）。"""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


# 可重试的 HTTP 状态码
RETRYABLE_STATUS = (408, 409, 429, 500, 502, 503, 504)

MAX_ATTEMPTS = 4

BACKOFF_BASE_S = 2.0


def _build_endpoint(base_url: str) -> str:
    """把 base_url 规范化为 chat/completions 端点。"""

    base = base_url.strip().rstrip("/")

    if base.endswith("/chat/completions"):
        return base

    return base + "/chat/completions"


class LLMClient:
    """OpenAI 兼容接口的最小封装。"""

    def __init__(
        self,
        api_key: str,
        base_url: str,
        model: str,
        temperature: float = 0.0,
        timeout_s: float = 180.0
    ) -> None:

        if not api_key:
            raise LLMError("API Key 为空，无法初始化 LLM 客户端。")

        self._endpoint = _build_endpoint(base_url)
        self._model = model
        self._temperature = temperature
        self._timeout_s = timeout_s
        self._api_key = api_key

        self._client = self._new_client()

    # --------------------------------------------------
    # 资源管理
    # --------------------------------------------------

    def _new_client(self) -> httpx.Client:
        """新建 httpx 客户端（复用连接池）。"""

        return httpx.Client(
            timeout=httpx.Timeout(
                self._timeout_s, connect=min(30.0, self._timeout_s)
            ),
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json"
            },
            follow_redirects=True
        )

    def _reset_client(self) -> None:
        """连接被对端重置后，丢弃坏连接池再重试。"""

        try:
            self._client.close()

        except Exception:
            pass

        self._client = self._new_client()

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "LLMClient":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    # --------------------------------------------------
    # 属性
    # --------------------------------------------------

    @property
    def model(self) -> str:
        return self._model

    @property
    def endpoint(self) -> str:
        return self._endpoint

    # --------------------------------------------------
    # 调用
    # --------------------------------------------------

    def chat(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        tool_choice: str = "auto"
    ) -> dict:
        """发起一次对话，返回 assistant 消息字典。

        返回结构至少包含：
            {"role": "assistant", "content": str | None,
             "tool_calls": [...] (可选)}
        并附带内部字段 "_usage"（上游用量信息，可能为空字典）。
        """

        payload: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "temperature": self._temperature,
            "stream": False
        }

        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice

        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        last_error: Exception | None = None

        for attempt in range(1, MAX_ATTEMPTS + 1):

            try:
                response = self._client.post(
                    self._endpoint,
                    content=body,
                    headers={"Content-Type": "application/json"}
                )

            except httpx.TimeoutException as exc:
                last_error = LLMError(
                    f"LLM 请求超时（{self._timeout_s:.0f}s，第 {attempt} 次）"
                )
                last_error.__cause__ = exc
                self._reset_client()

            except httpx.HTTPError as exc:
                last_error = LLMError(
                    f"LLM 网络错误：{type(exc).__name__}: {exc}"
                    f"（第 {attempt} 次）"
                )
                last_error.__cause__ = exc
                self._reset_client()

            else:
                if response.status_code == 200:
                    return self._parse_message(response)

                snippet = response.text[:400].replace("\n", " ")

                last_error = LLMError(
                    f"LLM 返回 HTTP {response.status_code}：{snippet}",
                    status=response.status_code
                )

                if response.status_code not in RETRYABLE_STATUS:
                    raise last_error

            if attempt < MAX_ATTEMPTS:
                time.sleep(BACKOFF_BASE_S * attempt)

        raise last_error or LLMError("LLM 调用失败（未知原因）")

    # --------------------------------------------------
    # 内部
    # --------------------------------------------------

    @staticmethod
    def _parse_message(response: httpx.Response) -> dict:
        """校验并提取 assistant 消息。"""

        try:
            data = response.json()

        except ValueError as exc:
            raise LLMError(
                f"LLM 响应不是合法 JSON：{response.text[:200]}"
            ) from exc

        if not isinstance(data, dict):
            raise LLMError("LLM 响应结构异常：顶层不是对象。")

        if data.get("error"):
            raise LLMError(f"LLM 返回错误：{data['error']}")

        choices = data.get("choices")

        if not isinstance(choices, list) or not choices:
            raise LLMError(
                "LLM 响应缺少 choices："
                + json.dumps(data, ensure_ascii=False)[:300]
            )

        message = choices[0].get("message")

        if not isinstance(message, dict):
            raise LLMError("LLM 响应缺少 choices[0].message。")

        message.setdefault("role", "assistant")
        message["_usage"] = data.get("usage") or {}
        message["_finish_reason"] = choices[0].get("finish_reason")

        return message
