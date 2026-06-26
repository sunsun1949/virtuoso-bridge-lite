"""Sub-agent base class — spawn → run → return → die.

Each sub-agent runs a Claude API tool-use loop with a specialised system
prompt, a restricted tool set, and a structured output schema.  When the
loop finishes (or exceeds ``max_turns``) the agent returns its result and
the instance is discarded.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from typing import Any

from virtuoso_bridge.agent.llm import LLMClient, LLMResponse
from virtuoso_bridge.agent.schemas import AGENT_SCHEMAS
from virtuoso_bridge.agent.tools import AGENT_TOOLS, get_handler

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------


@dataclass
class SubAgentResult:
    """Structured result from a sub-agent run."""

    agent_type: str
    status: str  # "success" | "failed" | "timeout"
    data: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    turns_used: int = 0
    tokens_used: int = 0


# ---------------------------------------------------------------------------
# System prompt loader
# ---------------------------------------------------------------------------


def _load_prompt(agent_type: str) -> str:
    """Load the system prompt for *agent_type* from ``prompts/<type>_system.md``."""
    from virtuoso_bridge.datafiles import read_resource

    filename = f"{agent_type}_system.md"
    try:
        return read_resource("virtuoso_bridge.agent.prompts", filename)
    except Exception:
        logger.warning(f"Could not load prompt for {agent_type}, using fallback.")
        return f"You are a {agent_type} agent for Cadence Virtuoso EDA automation."


# ---------------------------------------------------------------------------
# SubAgent
# ---------------------------------------------------------------------------


class SubAgent:
    """A specialised, short-lived agent that completes one task then dies.

    Parameters
    ----------
    agent_type:
        One of ``"plan"``, ``"sim"``, ``"check"``, ``"knowledge"``.
    model:
        Claude model ID.  Defaults to ``ANTHROPIC_MODEL`` env var or
        ``"claude-sonnet-4-6"``.
    max_turns:
        Maximum tool-use round-trips before forcing a result.
    api_key:
        Anthropic API key.  Defaults to ``ANTHROPIC_API_KEY`` env var.
    """

    def __init__(
        self,
        agent_type: str,
        *,
        model: str | None = None,
        max_turns: int = 12,
        api_key: str | None = None,
        provider: str | None = None,
        base_url: str | None = None,
    ) -> None:
        if agent_type not in AGENT_SCHEMAS:
            raise ValueError(f"Unknown agent_type: {agent_type}. Choose from {list(AGENT_SCHEMAS)}.")

        self.agent_type = agent_type
        self.system_prompt = _load_prompt(agent_type)
        self.tools = AGENT_TOOLS.get(agent_type, [])
        self.output_schema = AGENT_SCHEMAS[agent_type]
        self.max_turns = max_turns

        self._model = model  # None = use provider default
        self._client = LLMClient(provider=provider, api_key=api_key, base_url=base_url)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def run(self, input_data: dict[str, Any] | None = None) -> SubAgentResult:
        """Execute the agent loop.

        Parameters
        ----------
        input_data:
            Task-specific input (e.g. ``{"cellview": "opamp/two_stage"}``).
            Merged into the first user message.

        Returns
        -------
        SubAgentResult
            Structured result with status, data, and usage stats.
        """
        messages: list[dict] = []
        first_message = self._build_first_message(input_data or {})
        messages.append({"role": "user", "content": first_message})

        total_tokens = 0

        for turn in range(self.max_turns):
            try:
                response: LLMResponse = self._client.chat(
                    model=self._model,
                    system_prompt=self.system_prompt,
                    tools=self.tools,
                    messages=messages,
                )
            except Exception as exc:
                logger.error(f"LLM call failed (turn {turn}): {exc}")
                return SubAgentResult(
                    agent_type=self.agent_type,
                    status="failed",
                    error=str(exc),
                    turns_used=turn,
                    tokens_used=total_tokens,
                )

            total_tokens += response.usage.input_tokens + response.usage.output_tokens

            # Process response blocks (unified ContentBlock format)
            text_blocks = []
            tool_calls = []

            for block in response.content:
                if block.type == "text":
                    text_blocks.append(block.text)
                elif block.type == "tool_use":
                    tool_calls.append(block)

            # Build assistant message for history (Anthropic format internally)
            assistant_content = []
            for block in response.content:
                if block.type == "text":
                    assistant_content.append({"type": "text", "text": block.text})
                elif block.type == "tool_use":
                    assistant_content.append({
                        "type": "tool_use",
                        "id": block.id,
                        "name": block.name,
                        "input": block.input,
                    })
            messages.append({"role": "assistant", "content": assistant_content})

            # If no tool calls, the agent is done → try to extract result
            if not tool_calls:
                result_text = "\n".join(text_blocks)
                data = self._extract_json(result_text)
                return SubAgentResult(
                    agent_type=self.agent_type,
                    status="success",
                    data=data,
                    turns_used=turn + 1,
                    tokens_used=total_tokens,
                )

            # Execute tool calls and collect results
            tool_results = []
            for tc in tool_calls:
                handler = get_handler(tc.name)
                if handler is None:
                    result = {"error": f"Unknown tool: {tc.name}"}
                else:
                    try:
                        result = handler(**tc.input)
                    except Exception as exc:
                        logger.error(f"Tool {tc.name} failed: {exc}")
                        result = {"error": str(exc)}
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": tc.id,
                    "content": json.dumps(result, ensure_ascii=False, default=str),
                })

            messages.append({"role": "user", "content": tool_results})

        # Max turns reached — force final extraction
        logger.warning(f"{self.agent_type} agent hit max_turns ({self.max_turns})")
        try:
            response = self._client.chat(
                model=self._model,
                system_prompt=self.system_prompt + "\n\nYou have reached the maximum number of turns. Output your final result as JSON now. Do NOT call any more tools.",
                tools=[],  # no tools — force text output
                messages=messages,
                max_tokens=2048,
            )
            text = "".join(b.text for b in response.content if b.type == "text")
            data = self._extract_json(text)
            return SubAgentResult(
                agent_type=self.agent_type,
                status="success",
                data=data,
                turns_used=self.max_turns,
                tokens_used=total_tokens,
            )
        except Exception as exc:
            return SubAgentResult(
                agent_type=self.agent_type,
                status="timeout",
                error=str(exc),
                turns_used=self.max_turns,
                tokens_used=total_tokens,
            )

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _build_first_message(self, input_data: dict[str, Any]) -> str:
        """Build the initial user message with task context."""
        parts = ["Complete the following task. Output your result as a JSON object conforming to the schema below.\n"]
        parts.append(f"## Task Input\n```json\n{json.dumps(input_data, indent=2, ensure_ascii=False)}\n```\n")
        parts.append(f"## Required Output Schema\n```json\n{json.dumps(self.output_schema, indent=2)}\n```\n")
        parts.append("Use the available tools to gather information, then produce the final JSON. Do NOT ask for confirmation — use tools directly.")
        return "\n".join(parts)

    @staticmethod
    def _extract_json(text: str) -> dict[str, Any]:
        """Try to extract a JSON object from *text*.  Falls back to raw text."""
        text = text.strip()
        # Try direct parse
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass
        # Try extracting from markdown code block
        import re
        m = re.search(r'```(?:json)?\s*\n?(.*?)\n?```', text, re.DOTALL)
        if m:
            try:
                return json.loads(m.group(1))
            except json.JSONDecodeError:
                pass
        # Fallback: wrap raw text
        return {"raw_output": text}
