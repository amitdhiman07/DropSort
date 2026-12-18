"""DropSort desktop agent: understanding (rules + optional Ollama), tools, and voice replies."""

from dropsort.agent.agent import AgentSession
from dropsort.agent.rules_nlu import AgentIntent, parse
from dropsort.agent.tools import TOOL_SPECS, ToolResult

__all__ = ["AgentSession", "AgentIntent", "parse", "TOOL_SPECS", "ToolResult"]
