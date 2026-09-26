"""Plugin model: the manifest (declared) and the descriptor (normalized, installable)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from langchain_core.tools import BaseTool

from regnexe.marketplace.capability import CapabilityDescriptor, CapabilityType, SkillSpec


@dataclass
class PluginManifest:
    """What a manifest file (``plugin.yaml`` or ``.claude-plugin/plugin.json``) declares.

    Fields left unset fall back to caller-supplied defaults (e.g. ``plugin_id`` to the
    plugin directory's name) rather than inside this class, since a manifest doesn't know
    which directory it was read from.
    """

    plugin_id: str | None = None
    name: str | None = None
    version: str | None = None
    description: str | None = None
    tags: list[str] = field(default_factory=list)


@dataclass
class PluginDescriptor:
    plugin_id: str
    name: str | None = None
    version: str | None = None
    description: str | None = None
    tags: list[str] = field(default_factory=list)
    capabilities: list[CapabilityDescriptor] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    @staticmethod
    def builder() -> PluginDescriptorBuilder:
        return PluginDescriptorBuilder()


class PluginDescriptorBuilder:
    """Fluent builder mirroring regnexe-agent's PluginDescriptor.Builder.

    ``tool()`` / ``skill_config()`` / ``sub_agent_config()`` wrap raw objects into
    CapabilityDescriptors id'd ``"<plugin_id>.<name>"``, deferred to ``build()`` so call
    order doesn't matter -- one call can bundle a whole mixed-type plugin.
    """

    def __init__(self) -> None:
        self._plugin_id: str | None = None
        self._version: str | None = None
        self._name: str | None = None
        self._description: str | None = None
        self._tags: list[str] = []
        self._capabilities: list[CapabilityDescriptor] = []
        self._metadata: dict[str, Any] = {}
        self._tools: list[BaseTool] = []
        self._skills: list[SkillSpec] = []
        self._sub_agents: list[dict[str, Any]] = []

    def plugin_id(self, plugin_id: str) -> PluginDescriptorBuilder:
        self._plugin_id = plugin_id
        return self

    def version(self, version: str) -> PluginDescriptorBuilder:
        self._version = version
        return self

    def name(self, name: str) -> PluginDescriptorBuilder:
        self._name = name
        return self

    def description(self, description: str) -> PluginDescriptorBuilder:
        self._description = description
        return self

    def tags(self, tags: list[str]) -> PluginDescriptorBuilder:
        self._tags = tags
        return self

    def capabilities(self, capabilities: list[CapabilityDescriptor]) -> PluginDescriptorBuilder:
        self._capabilities = capabilities
        return self

    def metadata(self, metadata: dict[str, Any]) -> PluginDescriptorBuilder:
        self._metadata = metadata
        return self

    def tool(self, *tools: BaseTool) -> PluginDescriptorBuilder:
        """Wraps each tool into an MCP_TOOL capability, id'd ``"<plugin_id>.<tool.name>"``."""
        self._tools.extend(tools)
        return self

    def skill_config(self, *skills: SkillSpec) -> PluginDescriptorBuilder:
        """Wraps each SkillSpec into a SKILL capability, id'd ``"<plugin_id>.<skill.name>"``."""
        self._skills.extend(skills)
        return self

    def sub_agent_config(self, *configs: dict[str, Any]) -> PluginDescriptorBuilder:
        """Wraps each dict (name/description/system_prompt/tools/model) into a SUB_AGENT
        capability, id'd ``"<plugin_id>.<config['name']>"``.

        ``tools`` may be private BaseTool objects or str names of marketplace tools;
        ``model`` may be a ``"vendor:model"`` string or a chat model overriding the parent's.
        """
        self._sub_agents.extend(configs)
        return self

    def build(self) -> PluginDescriptor:
        if (self._tools or self._skills or self._sub_agents) and not self._plugin_id:
            raise ValueError(
                "plugin_id must be set before adding tool/skill_config/sub_agent_config"
            )

        caps = list(self._capabilities)
        for t in self._tools:
            caps.append(
                CapabilityDescriptor(
                    capability_id=f"{self._plugin_id}.{t.name}",
                    plugin_id=self._plugin_id,
                    type=CapabilityType.MCP_TOOL,
                    tool=t,
                )
            )
        for s in self._skills:
            caps.append(
                CapabilityDescriptor(
                    capability_id=f"{self._plugin_id}.{s.name}",
                    plugin_id=self._plugin_id,
                    type=CapabilityType.SKILL,
                    skill=s,
                )
            )
        for c in self._sub_agents:
            caps.append(
                CapabilityDescriptor(
                    capability_id=f"{self._plugin_id}.{c['name']}",
                    plugin_id=self._plugin_id,
                    type=CapabilityType.SUB_AGENT,
                    sub_agent=c,
                )
            )

        return PluginDescriptor(
            plugin_id=self._plugin_id,
            name=self._name,
            version=self._version,
            description=self._description,
            tags=self._tags,
            capabilities=caps,
            metadata=self._metadata,
        )
