"""Capability model: what a plugin registers into the marketplace."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

from langchain_core.tools import BaseTool


class CapabilityType(Enum):
    MCP_TOOL = "mcp_tool"
    SKILL = "skill"
    SUB_AGENT = "sub_agent"


@dataclass
class SkillSpec:
    """A skill: instructions the main agent follows, plus optional bundled files.

    Skills run inside the main agent's own context and share all of its tools (unlike a
    sub-agent, which is an isolation boundary). ``allowed_tools`` is informational, as in
    Claude Code: it never restricts what the agent can call.

    Two origins:

    - **Disk skill** -- ``path`` is a directory containing ``SKILL.md`` (plus optional
      ``references/``, ``scripts/`` ...). deepagents lists it in the system prompt and the
      model reads the rest on demand; running bundled scripts needs a shell-capable
      backend (see ``RegnexeAgentBuilder.with_backend``).
    - **Code-defined skill** -- ``path`` is ``None``; ``instructions`` is the whole skill.
      It is exposed to deepagents as a virtual ``SKILL.md`` and needs no disk access.
    """

    name: str
    description: str = ""
    instructions: str = ""
    path: str | None = None
    allowed_tools: list[str] = field(default_factory=list)
    license: str | None = None
    metadata: dict[str, Any] | None = None


@dataclass
class CapabilityDescriptor:
    """A single capability exposed by a plugin.

    Exactly one backing field is set, according to ``type``: ``tool`` (MCP_TOOL),
    ``skill`` (SKILL) or ``sub_agent`` (SUB_AGENT, a deepagents SubAgent dict).
    ``name``/``description`` default to the backing object's own.
    """

    capability_id: str
    plugin_id: str
    type: CapabilityType
    name: str = ""
    description: str = ""
    tags: list[str] = field(default_factory=list)
    tool: Callable | BaseTool | None = None
    skill: SkillSpec | None = None
    sub_agent: Any | None = None

    def __post_init__(self) -> None:
        if self.type == CapabilityType.SKILL and self.tool is not None:
            raise ValueError("SKILL capabilities never own tools; do not set tool.")
        backing: Any = None
        if self.type == CapabilityType.MCP_TOOL and self.tool is not None:
            backing = self.tool
        elif self.type == CapabilityType.SKILL and self.skill is not None:
            backing = self.skill
        elif self.type == CapabilityType.SUB_AGENT and self.sub_agent is not None:
            backing = self.sub_agent
        if backing is None:
            return
        if isinstance(backing, dict):
            default_name, default_description = (
                backing.get("name", ""),
                backing.get("description", ""),
            )
        else:
            default_name = getattr(backing, "name", "")
            default_description = getattr(backing, "description", "")
        if not self.name:
            self.name = default_name or ""
        if not self.description:
            self.description = default_description or ""
