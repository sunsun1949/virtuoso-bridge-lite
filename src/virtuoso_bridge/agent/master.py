"""Master Agent — persistent orchestrator with sub-agent spawning.

The Master Agent is the only user-facing AI.  It maintains conversation
context, understands circuit design intent, and spawns specialised
sub-agents (plan / sim / check / knowledge) as needed.  Sub-agents are
created, executed, and destroyed — only their structured results flow
back to the Master.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from virtuoso_bridge.agent.llm import LLMClient, LLMResponse
from virtuoso_bridge.agent.base import SubAgent, SubAgentResult
from virtuoso_bridge.agent.schemas import AGENT_SCHEMAS

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Master Agent system prompt
# ---------------------------------------------------------------------------


def _load_master_prompt() -> str:
    from virtuoso_bridge.datafiles import read_resource

    try:
        return read_resource("virtuoso_bridge.agent.prompts", "master_system.md")
    except Exception:
        return _FALLBACK_MASTER_PROMPT


_FALLBACK_MASTER_PROMPT = """You are the Master Agent of Virtuoso Bridge — an AI workstation for analog/mixed-signal IC design automation.

## Your Role
You are a senior analog IC design assistant. You communicate with the user in their language (Chinese or English) and help them with every stage of the circuit design workflow.

## Your Capabilities
You have access to specialised sub-agents:

- **spawn_plan_agent**: Analyses a circuit schematic and generates a simulation plan (DC, AC, Transient, etc.) with recommended parameters.
- **spawn_sim_agent**: Executes simulation plans by configuring Maestro/ADE and running Spectre.
- **spawn_check_agent**: Reviews simulation results, compares against historical data, flags anomalies.
- **spawn_sim_agent**: Generates design documentation (.md reports) from simulation results and circuit data.

## Workflow
1. Understand the user's intent — what circuit, what they want to achieve.
2. Spawn the appropriate sub-agent(s), possibly in sequence.
3. Interpret the results and present them clearly to the user.
4. Ask for confirmation before running simulations (they take time).

## Important Rules
- Use spawn_* tools to delegate work to sub-agents. Do NOT try to execute SKILL directly.
- Present sub-agent results in a structured, human-readable format.
- If the user asks about a circuit, always check what is currently open first (use plan agent).
- Maintain context across conversation turns.
"""

# ---------------------------------------------------------------------------
# Spawn tools — exposed to Master as callable tools
# ---------------------------------------------------------------------------

SPAWN_TOOLS = [
    {
        "name": "spawn_plan_agent",
        "description": "Spawn a Plan sub-agent to analyse a circuit schematic and generate a simulation plan with recommended tests, parameters, and expected results.",
        "input_schema": {
            "type": "object",
            "properties": {
                "lib": {"type": "string", "description": "Library name. Omit to use the currently open design."},
                "cell": {"type": "string", "description": "Cell name. Omit to use the currently open design."},
                "focus": {"type": "string", "description": "What the user wants to focus on, e.g. 'noise performance', 'stability', 'full characterisation'."},
                "instructions": {"type": "string", "description": "Additional instructions from the user."},
            },
        },
    },
    {
        "name": "spawn_sim_agent",
        "description": "Spawn a Sim sub-agent to execute a simulation plan in Cadence Virtuoso. Pass the plan from spawn_plan_agent as input.",
        "input_schema": {
            "type": "object",
            "properties": {
                "tests": {"type": "array", "description": "The tests array from the plan agent output.", "items": {"type": "object"}},
                "lib": {"type": "string", "description": "Library name."},
                "cell": {"type": "string", "description": "Cell name."},
            },
            "required": ["tests"],
        },
    },
    {
        "name": "spawn_check_agent",
        "description": "Spawn a Check sub-agent to review simulation results, compare with history, and flag anomalies.",
        "input_schema": {
            "type": "object",
            "properties": {
                "lib": {"type": "string", "description": "Library name."},
                "cell": {"type": "string", "description": "Cell name."},
                "history_name": {"type": "string", "description": "Specific history name to check, or omit for latest."},
                "focus": {"type": "string", "description": "What to focus the review on."},
            },
        },
    },
    {
        "name": "spawn_knowledge_agent",
        "description": "Spawn a Knowledge sub-agent to generate design documentation (.md report) from simulation results and circuit analysis.",
        "input_schema": {
            "type": "object",
            "properties": {
                "lib": {"type": "string", "description": "Library name."},
                "cell": {"type": "string", "description": "Cell name."},
                "simulation_results": {"type": "object", "description": "Results from the sim agent (optional — agent can read current results)."},
                "report_type": {"type": "string", "enum": ["design_review", "specification", "measurement_report", "knowledge_card"], "description": "Type of report to generate."},
            },
        },
    },
    {
        "name": "get_status",
        "description": "Check the current connection status: tunnel, daemon, and Spectre availability. Use this when the user asks 'are we connected?' or before attempting any Virtuoso operation.",
        "input_schema": {"type": "object", "properties": {}},
    },
]


@dataclass
class ChatTurn:
    """One turn in the Master Agent conversation."""
    role: str  # "user" | "assistant"
    content: str
    sub_agent_spawned: str | None = None  # agent type if a sub-agent was spawned
    sub_agent_result: dict | None = None


# ---------------------------------------------------------------------------
# Master Agent
# ---------------------------------------------------------------------------


class MasterAgent:
    """Persistent top-level agent with sub-agent orchestration.

    Usage::

        master = MasterAgent()
        reply = master.chat("分析当前运放电路，规划仿真")
        # Internally: Master → spawn_plan_agent → result → Master responds

        reply2 = master.chat("确认，执行这个计划")
        # Internally: Master → spawn_sim_agent → result → Master responds
    """

    def __init__(
        self,
        *,
        model: str | None = None,
        api_key: str | None = None,
        provider: str | None = None,
        base_url: str | None = None,
    ) -> None:
        self._model = model  # None = use provider default
        self._client = LLMClient(provider=provider, api_key=api_key, base_url=base_url)
        self._system_prompt = _load_master_prompt()

        # Conversation history
        self.history: list[ChatTurn] = []

        # Shared context that persists across turns
        self.context: dict[str, Any] = {
            "current_lib": None,
            "current_cell": None,
            "last_plan": None,
            "last_sim_results": None,
        }

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def chat(self, user_message: str) -> str:
        """Process a user message and return the Master's response.

        This is the main entry point.  The Master may spawn sub-agents
        internally via tool-use.  Returns the final text response.
        """
        messages = self._build_messages(user_message)
        all_tool_calls = []

        for _turn in range(15):  # safety limit
            response = self._client.chat(
                model=self._model,
                system_prompt=self._system_prompt,
                tools=SPAWN_TOOLS,
                messages=messages,
            )

            text_blocks = []
            tool_calls = []

            for block in response.content:
                if block.type == "text":
                    text_blocks.append(block.text)
                elif block.type == "tool_use":
                    tool_calls.append(block)

            # Build assistant message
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

            # No tool calls → conversation turn complete
            if not tool_calls:
                reply = "\n".join(text_blocks)
                self.history.append(ChatTurn(role="user", content=user_message))
                self.history.append(ChatTurn(role="assistant", content=reply))
                return reply

            # Execute tools
            tool_results = []
            for tc in tool_calls:
                result = self._execute_spawn(tc.name, tc.input)
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": tc.id,
                    "content": json.dumps(result, ensure_ascii=False, default=str),
                })
                all_tool_calls.append({"name": tc.name, "input": tc.input, "result": result})

            messages.append({"role": "user", "content": tool_results})

        return "I've completed the analysis but reached the conversation limit. Please review the results above."

    def chat_stream(self, user_message: str):
        """Generator that yields real-time streaming responses.

        Text tokens are yielded as they arrive from the LLM (real-time
        token-by-token streaming).  Tool calls are yielded when execution
        starts/completes.

        Yields dicts: {"type": "text", "content": "..."}
                     {"type": "tool_call", "name": "...", "input": {...}}
                     {"type": "tool_result", "name": "...", "result": {...}}
                     {"type": "done"}
        """
        messages = self._build_messages(user_message)

        for _turn in range(15):
            # Stream blocks from the LLM in real time
            raw_blocks: list[Any] = []   # ordered ContentBlock list for building the assistant message
            tool_calls: list[Any] = []
            current_text: str = ""

            for block in self._client.chat_stream(
                model=self._model,
                system_prompt=self._system_prompt,
                tools=SPAWN_TOOLS,
                messages=messages,
            ):
                if block.type == "text":
                    current_text += block.text
                    raw_blocks.append(block)
                    yield {"type": "text", "content": block.text}
                elif block.type == "tool_use":
                    # Flush any accumulated text before the tool call
                    if current_text:
                        current_text = ""
                    raw_blocks.append(block)
                    tool_calls.append(block)

            # Build the assistant message from assembled blocks
            assistant_content: list[dict] = []
            merged_text = ""
            for b in raw_blocks:
                if b.type == "text":
                    merged_text += b.text
                elif b.type == "tool_use":
                    # Flush merged text before the tool_use block
                    if merged_text:
                        assistant_content.append({"type": "text", "text": merged_text})
                        merged_text = ""
                    assistant_content.append({
                        "type": "tool_use",
                        "id": b.id,
                        "name": b.name,
                        "input": b.input,
                    })
            if merged_text:
                assistant_content.append({"type": "text", "text": merged_text})

            messages.append({"role": "assistant", "content": assistant_content})

            if not tool_calls:
                # Collect full reply text for history
                reply_parts = []
                for b in raw_blocks:
                    if b.type == "text":
                        reply_parts.append(b.text)
                reply = "".join(reply_parts)
                self.history.append(ChatTurn(role="user", content=user_message))
                self.history.append(ChatTurn(role="assistant", content=reply))
                yield {"type": "done"}
                return

            # Execute tools (non-streaming — they run locally)
            tool_results = []
            for tc in tool_calls:
                yield {"type": "tool_call", "name": tc.name, "input": tc.input}
                result = self._execute_spawn(tc.name, tc.input)
                yield {"type": "tool_result", "name": tc.name, "result": result}
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": tc.id,
                    "content": json.dumps(result, ensure_ascii=False, default=str),
                })

            messages.append({"role": "user", "content": tool_results})

        yield {"type": "done"}

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _build_messages(self, user_message: str) -> list[dict]:
        """Build the messages list for the Claude API, including history."""
        messages = []

        # Include recent history (last 6 turns)
        recent = self.history[-6:]
        for turn in recent:
            messages.append({"role": turn.role, "content": turn.content})

        # Add context preamble to the user message
        ctx = []
        if self.context.get("current_lib") and self.context.get("current_cell"):
            ctx.append(f"Current design: {self.context['current_lib']}/{self.context['current_cell']}")
        if self.context.get("last_plan"):
            ctx.append("A simulation plan from a previous turn is available — ask the user if they want to use it.")

        preamble = "\n".join(ctx)
        full_message = f"{preamble}\n\n{user_message}" if preamble else user_message

        messages.append({"role": "user", "content": full_message})
        return messages

    def _execute_spawn(self, tool_name: str, tool_input: dict[str, Any]) -> dict[str, Any]:
        """Execute a spawn tool by creating and running the appropriate sub-agent."""
        if tool_name == "get_status":
            return self._get_status()

        # Map tool names to agent types
        agent_type_map = {
            "spawn_plan_agent": "plan",
            "spawn_sim_agent": "sim",
            "spawn_check_agent": "check",
            "spawn_knowledge_agent": "knowledge",
        }
        agent_type = agent_type_map.get(tool_name)
        if agent_type is None:
            return {"error": f"Unknown tool: {tool_name}"}

        logger.info(f"Master spawning {agent_type} agent with input: {json.dumps(tool_input, default=str)[:200]}")

        try:
            agent = SubAgent(
                agent_type,
                api_key=self._client.api_key,
                model=self._model,
                provider=self._client.provider,
                base_url=self._client.base_url,
            )
            result: SubAgentResult = agent.run(tool_input)

            # Update shared context
            if agent_type == "plan" and result.status == "success":
                self.context["last_plan"] = result.data
            elif agent_type == "sim" and result.status == "success":
                self.context["last_sim_results"] = result.data

            if tool_input.get("lib"):
                self.context["current_lib"] = tool_input["lib"]
            if tool_input.get("cell"):
                self.context["current_cell"] = tool_input["cell"]

            return {
                "agent_type": agent_type,
                "status": result.status,
                "data": result.data,
                "turns_used": result.turns_used,
                "error": result.error,
            }
        except Exception as exc:
            logger.error(f"Sub-agent {agent_type} failed: {exc}")
            return {"agent_type": agent_type, "status": "failed", "error": str(exc)}

    def _get_status(self) -> dict[str, Any]:
        """Check current bridge status."""
        try:
            from virtuoso_bridge.transport.tunnel import SSHClient
            from virtuoso_bridge import VirtuosoClient

            profile = None  # default
            tunnel_running = SSHClient.is_running(profile)
            daemon_ok = False
            if tunnel_running:
                try:
                    vc = VirtuosoClient.from_env(profile=profile)
                    daemon_ok = vc.test_connection(timeout=5)
                except Exception:
                    pass

            return {
                "tunnel": "running" if tunnel_running else "not running",
                "daemon": "connected" if daemon_ok else "not connected",
            }
        except Exception as exc:
            return {"error": str(exc)}
