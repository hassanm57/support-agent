"""Thin client for any OpenAI-compatible server (here: llama.cpp running Qwen3)."""

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Protocol

from openai import OpenAI

from app.config import get_settings


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass
class LLMResult:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0


class LLM(Protocol):
    model: str

    def chat(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        schema: dict | None = None,
        thinking: bool = False,
        max_tokens: int = 700,
        temperature: float = 0,
        require_tool: bool = False,
    ) -> LLMResult: ...


class LocalLLM:
    def __init__(self, base_url: str, api_key: str, model: str, timeout: float):
        self.model = model
        self._client = OpenAI(base_url=base_url, api_key=api_key, timeout=timeout, max_retries=1)

    def chat(
        self,
        messages,
        tools=None,
        schema=None,
        thinking=False,
        max_tokens=700,
        temperature=0,
        require_tool=False,
    ) -> LLMResult:
        request: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "extra_body": {"chat_template_kwargs": {"enable_thinking": thinking}},
        }
        if tools:
            request["tools"] = tools
            if require_tool:
                request["tool_choice"] = "required"
        if schema:
            request["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "answer", "strict": True, "schema": schema},
            }
        response = self._client.chat.completions.create(**request)
        message = response.choices[0].message
        calls = []
        for call in message.tool_calls or []:
            try:
                arguments = json.loads(call.function.arguments or "{}")
            except json.JSONDecodeError:
                arguments = {"invalid_json": call.function.arguments}
            if not isinstance(arguments, dict):
                arguments = {"invalid_json": arguments}
            calls.append(ToolCall(call.id, call.function.name, arguments))
        text = re.sub(r"<think>.*?</think>", "", message.content or "", flags=re.DOTALL).strip()
        usage = response.usage
        return LLMResult(
            text,
            calls,
            usage.prompt_tokens if usage else 0,
            usage.completion_tokens if usage else 0,
        )


@lru_cache
def get_llm() -> LLM:
    s = get_settings()
    return LocalLLM(s.llm_base_url, s.llm_api_key.get_secret_value(), s.llm_model, s.llm_timeout)
