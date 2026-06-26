"""Multi-Agent system for circuit-native EDA automation.

Architecture:
  Master Agent (persistent) ←→ User
      │
      ├── spawn Plan Agent → return → die
      ├── spawn Sim Agent  → return → die
      ├── spawn Check Agent → return → die
      └── spawn Knowledge Agent → return → die
"""

from virtuoso_bridge.agent.base import SubAgent, SubAgentResult
from virtuoso_bridge.agent.master import MasterAgent
from virtuoso_bridge.agent.schemas import (
    PLAN_OUTPUT_SCHEMA,
    SIM_OUTPUT_SCHEMA,
    CHECK_OUTPUT_SCHEMA,
    KNOWLEDGE_OUTPUT_SCHEMA,
)

__all__ = [
    "SubAgent",
    "SubAgentResult",
    "MasterAgent",
    "PLAN_OUTPUT_SCHEMA",
    "SIM_OUTPUT_SCHEMA",
    "CHECK_OUTPUT_SCHEMA",
    "KNOWLEDGE_OUTPUT_SCHEMA",
]
