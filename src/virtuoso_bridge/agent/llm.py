"""Provider-agnostic LLM client for the agent system.

Supports:
- **Anthropic** — native ``anthropic`` SDK (Claude models)
- **OpenAI-compatible** — ``openai`` SDK (DeepSeek, GPT, etc.)

Configuration via environment variables:

  VB_LLM_PROVIDER    "anthropic" (default) | "deepseek" | "openai"
  VB_LLM_API_KEY     API key (falls back to ANTHROPIC_API_KEY or OPENAI_API_KEY)
  VB_LLM_BASE_URL    Base URL for OpenAI-compatible providers
  VB_LLM_MODEL       Model name override (provider-specific default otherwise)

All internal code uses the unified ``LLMClient`` interface.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from collections.abc import Generator
from typing import Any

logger = logging.getLogger(__name__)

# ===================================================================
# Unified data types
# ===================================================================


@dataclass
class ContentBlock:
    """A single block in a response — either text or a tool-use request."""
    type: str           # "text" | "tool_use"
    text: str = ""      # set when type == "text"
    id: str = ""        # set when type == "tool_use"
    name: str = ""      # set when type == "tool_use"
    input: dict[str, Any] = field(default_factory=dict)  # set when type == "tool_use"


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass
class LLMResponse:
    content: list[ContentBlock] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)


# ===================================================================
# Provider detection
# ===================================================================


def _resolve_provider() -> str:
    provider = os.getenv("VB_LLM_PROVIDER", "").strip().lower()
    if provider:
        return provider
    # Fallback: if ANTHROPIC_API_KEY is set, use anthropic
    if os.getenv("ANTHROPIC_API_KEY", "").strip():
        return "anthropic"
    # If OPENAI_API_KEY is set, use openai
    if os.getenv("OPENAI_API_KEY", "").strip():
        return "openai"
    # Default: try anthropic
    return "anthropic"


def _resolve_api_key(provider: str) -> str:
    # Explicit
    explicit = os.getenv("VB_LLM_API_KEY", "").strip()
    if explicit:
        return explicit
    # Provider-specific
    if provider == "anthropic":
        return os.getenv("ANTHROPIC_API_KEY", "").strip()
    # OpenAI / DeepSeek / any compatible
    return os.getenv("OPENAI_API_KEY", "").strip() or os.getenv("ANTHROPIC_API_KEY", "").strip()


def _resolve_model(provider: str) -> str:
    explicit = os.getenv("VB_LLM_MODEL", "").strip()
    if explicit:
        return explicit
    # Provider-specific defaults
    defaults = {
        "anthropic": "claude-sonnet-4-6",
        "deepseek": "deepseek-chat",
        "openai": "gpt-4o",
    }
    return defaults.get(provider, "deepseek-chat")


def _resolve_base_url(provider: str) -> str | None:
    explicit = os.getenv("VB_LLM_BASE_URL", "").strip()
    if explicit:
        return explicit
    defaults = {
        "deepseek": "https://api.deepseek.com/v1",
    }
    return defaults.get(provider, None)


# ===================================================================
# Format conversion: internal ↔ Anthropic / OpenAI
# ===================================================================


def _tools_to_anthropic(tools: list[dict]) -> list[dict]:
    """Tools are already stored in Anthropic format internally."""
    return tools


def _tools_to_openai(tools: list[dict]) -> list[dict]:
    """Convert Anthropic-format tools to OpenAI function-calling format."""
    openai_tools = []
    for t in tools:
        openai_tools.append({
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t.get("description", ""),
                "parameters": t.get("input_schema", {"type": "object", "properties": {}}),
            },
        })
    return openai_tools


def _messages_to_anthropic(messages: list[dict]) -> list[dict]:
    """Messages are already stored in Anthropic format internally."""
    return messages


def _messages_to_openai(messages: list[dict], system_prompt: str) -> list[dict]:
    """Convert Anthropic-format messages to OpenAI format, prepending system prompt."""
    openai_msgs: list[dict] = []

    # System prompt as first message
    if system_prompt:
        openai_msgs.append({"role": "system", "content": system_prompt})

    for msg in messages:
        role = msg["role"]
        content = msg["content"]

        if role == "user":
            if isinstance(content, str):
                openai_msgs.append({"role": "user", "content": content})
            elif isinstance(content, list):
                # Anthropic tool_result blocks → OpenAI tool messages
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "tool_result":
                        openai_msgs.append({
                            "role": "tool",
                            "tool_call_id": block["tool_use_id"],
                            "content": block["content"],
                        })
                    elif isinstance(block, dict) and block.get("type") == "text":
                        openai_msgs.append({"role": "user", "content": block["text"]})
                    else:
                        openai_msgs.append({"role": "user", "content": str(block)})

        elif role == "assistant":
            if isinstance(content, list):
                text_parts = []
                tool_calls = []
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "text":
                        text_parts.append(block["text"])
                    elif isinstance(block, dict) and block.get("type") == "tool_use":
                        tool_calls.append({
                            "id": block["id"],
                            "type": "function",
                            "function": {
                                "name": block["name"],
                                "arguments": _json_dumps(block.get("input", {})),
                            },
                        })

                assistant_msg: dict[str, Any] = {"role": "assistant"}
                if text_parts:
                    assistant_msg["content"] = "\n".join(text_parts)
                else:
                    assistant_msg["content"] = None
                if tool_calls:
                    assistant_msg["tool_calls"] = tool_calls
                openai_msgs.append(assistant_msg)
            else:
                openai_msgs.append({"role": "assistant", "content": str(content)})

    return openai_msgs


def _json_dumps(obj: Any) -> str:
    import json
    return json.dumps(obj, ensure_ascii=False)


# ===================================================================
# Provider clients
# ===================================================================


class _AnthropicBackend:
    """Native Anthropic API backend."""

    def __init__(self, api_key: str, base_url: str | None = None) -> None:
        import anthropic
        kwargs = {"api_key": api_key}
        if base_url:
            kwargs["base_url"] = base_url
        self._client = anthropic.Anthropic(**kwargs)

    def chat(
        self,
        model: str,
        system_prompt: str,
        tools: list[dict],
        messages: list[dict],
        max_tokens: int = 4096,
    ) -> LLMResponse:
        response = self._client.messages.create(
            model=model,
            max_tokens=max_tokens,
            system=system_prompt,
            tools=_tools_to_anthropic(tools) if tools else None,
            messages=_messages_to_anthropic(messages),
        )

        blocks = []
        for b in response.content:
            if b.type == "text":
                blocks.append(ContentBlock(type="text", text=b.text))
            elif b.type == "tool_use":
                blocks.append(ContentBlock(
                    type="tool_use",
                    id=b.id,
                    name=b.name,
                    input=b.input,
                ))

        usage = Usage(
            input_tokens=getattr(response.usage, "input_tokens", 0),
            output_tokens=getattr(response.usage, "output_tokens", 0),
        )
        return LLMResponse(content=blocks, usage=usage)

    def chat_stream(
        self,
        model: str,
        system_prompt: str,
        tools: list[dict],
        messages: list[dict],
        max_tokens: int = 4096,
    ) -> Generator[ContentBlock, None, None]:
        """Stream response, yielding ContentBlock objects as they arrive.

        Text blocks are yielded as deltas (small chunks).  Tool-use blocks
        are yielded as complete blocks once the full tool input has been
        received.
        """
        with self._client.messages.stream(
            model=model,
            max_tokens=max_tokens,
            system=system_prompt,
            tools=_tools_to_anthropic(tools) if tools else None,
            messages=_messages_to_anthropic(messages),
        ) as stream:
            for event in stream:
                # Text deltas — yield immediately for real-time display
                if event.type == "text":
                    yield ContentBlock(type="text", text=event.text)
                # Content block complete — tool_use blocks are fully formed
                elif event.type == "content_block_stop":
                    cb = event.content_block
                    if cb.type == "tool_use":
                        yield ContentBlock(
                            type="tool_use",
                            id=cb.id,
                            name=cb.name,
                            input=cb.input,
                        )


class _OpenAIBackend:
    """OpenAI-compatible API backend (DeepSeek, GPT, etc.)."""

    def __init__(self, api_key: str, base_url: str | None = None) -> None:
        from openai import OpenAI
        kwargs: dict[str, Any] = {"api_key": api_key}
        if base_url:
            kwargs["base_url"] = base_url
        self._client = OpenAI(**kwargs)

    def chat(
        self,
        model: str,
        system_prompt: str,
        tools: list[dict],
        messages: list[dict],
        max_tokens: int = 4096,
    ) -> LLMResponse:
        openai_tools = _tools_to_openai(tools) if tools else None
        openai_msgs = _messages_to_openai(messages, system_prompt)

        kwargs: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": openai_msgs,
        }
        if openai_tools:
            kwargs["tools"] = openai_tools

        response = self._client.chat.completions.create(**kwargs)
        choice = response.choices[0]
        msg = choice.message

        blocks = []
        # Text content
        if msg.content:
            blocks.append(ContentBlock(type="text", text=msg.content))
        # Tool calls
        if msg.tool_calls:
            for tc in msg.tool_calls:
                import json
                try:
                    args = json.loads(tc.function.arguments)
                except (json.JSONDecodeError, AttributeError):
                    args = {}
                blocks.append(ContentBlock(
                    type="tool_use",
                    id=tc.id,
                    name=tc.function.name,
                    input=args,
                ))

        usage = Usage(
            input_tokens=getattr(response.usage, "prompt_tokens", 0),
            output_tokens=getattr(response.usage, "completion_tokens", 0),
        )
        return LLMResponse(content=blocks, usage=usage)

    def chat_stream(
        self,
        model: str,
        system_prompt: str,
        tools: list[dict],
        messages: list[dict],
        max_tokens: int = 4096,
    ) -> Generator[ContentBlock, None, None]:
        """Stream response, yielding ContentBlock objects as they arrive.

        Text deltas are yielded immediately.  Tool-call chunks are
        accumulated across multiple stream events and yielded as complete
        ``ContentBlock(type="tool_use")`` once ``finish_reason`` signals
        completion.
        """
        openai_tools = _tools_to_openai(tools) if tools else None
        openai_msgs = _messages_to_openai(messages, system_prompt)

        kwargs: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": openai_msgs,
            "stream": True,
        }
        if openai_tools:
            kwargs["tools"] = openai_tools

        stream = self._client.chat.completions.create(**kwargs)

        # Per-index accumulators for streaming tool calls
        tc_acc: dict[int, dict[str, str]] = {}  # index → {id, name, arguments}

        for chunk in stream:
            choice = chunk.choices[0]
            delta = choice.delta

            # Text delta — yield immediately
            if delta.content:
                yield ContentBlock(type="text", text=delta.content)

            # Tool-call deltas — accumulate by index
            if delta.tool_calls:
                for tc_delta in delta.tool_calls:
                    idx = tc_delta.index
                    if idx not in tc_acc:
                        tc_acc[idx] = {"id": "", "name": "", "arguments": ""}
                    acc = tc_acc[idx]
                    if tc_delta.id:
                        acc["id"] = tc_delta.id
                    if tc_delta.function:
                        if tc_delta.function.name:
                            acc["name"] = tc_delta.function.name
                        if tc_delta.function.arguments:
                            acc["arguments"] += tc_delta.function.arguments

            # Tool calls complete — yield accumulated blocks
            if choice.finish_reason == "tool_calls":
                import json
                for idx in sorted(tc_acc.keys()):
                    acc = tc_acc[idx]
                    try:
                        input_data = json.loads(acc["arguments"])
                    except (json.JSONDecodeError, ValueError):
                        input_data = {}
                    yield ContentBlock(
                        type="tool_use",
                        id=acc["id"],
                        name=acc["name"],
                        input=input_data,
                    )


# ===================================================================
# Unified client
# ===================================================================


class LLMClient:
    """Provider-agnostic LLM client.

    Usage::

        client = LLMClient()
        response = client.chat(
            model="deepseek-chat",
            system_prompt="You are helpful.",
            tools=[...],
            messages=[...],
        )
        for block in response.content:
            if block.type == "text":
                print(block.text)
            elif block.type == "tool_use":
                print(f"Tool call: {block.name}({block.input})")
    """

    def __init__(
        self,
        provider: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
    ) -> None:
        self.provider = provider or _resolve_provider()
        self.api_key = api_key or _resolve_api_key(self.provider)
        self.base_url = base_url or _resolve_base_url(self.provider)

        if not self.api_key:
            raise RuntimeError(
                "No LLM API key configured. Set one of:\n"
                "  VB_LLM_API_KEY — explicit key for any provider\n"
                "  ANTHROPIC_API_KEY — for Anthropic\n"
                "  OPENAI_API_KEY — for OpenAI/DeepSeek"
            )

        logger.info(f"LLM provider: {self.provider}, base_url: {self.base_url or '(default)'}")

        if self.provider == "anthropic":
            self._backend = _AnthropicBackend(self.api_key, None)
        else:
            # All OpenAI-compatible providers (deepseek, openai, custom)
            self._backend = _OpenAIBackend(self.api_key, self.base_url)

    def chat(
        self,
        *,
        model: str | None = None,
        system_prompt: str = "",
        tools: list[dict] | None = None,
        messages: list[dict] | None = None,
        max_tokens: int = 4096,
    ) -> LLMResponse:
        model = model or _resolve_model(self.provider)
        return self._backend.chat(
            model=model,
            system_prompt=system_prompt,
            tools=tools or [],
            messages=messages or [],
            max_tokens=max_tokens,
        )

    def chat_stream(
        self,
        *,
        model: str | None = None,
        system_prompt: str = "",
        tools: list[dict] | None = None,
        messages: list[dict] | None = None,
        max_tokens: int = 4096,
    ) -> Generator[ContentBlock, None, None]:
        """Stream response, yielding ContentBlock objects as they arrive.

        Text blocks are yielded as deltas (real-time token streaming).
        Tool-use blocks are yielded as complete blocks when fully received.

        Usage::

            for block in client.chat_stream(messages=[...], tools=[...]):
                if block.type == "text":
                    print(block.text, end="", flush=True)
                elif block.type == "tool_use":
                    print(f"\\nTool: {block.name}({block.input})")
        """
        model = model or _resolve_model(self.provider)
        yield from self._backend.chat_stream(
            model=model,
            system_prompt=system_prompt,
            tools=tools or [],
            messages=messages or [],
            max_tokens=max_tokens,
        )
