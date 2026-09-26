"""Load ``@plugin`` / ``@agent_skill`` / ``@agent_subagent`` decorated instances."""

from __future__ import annotations

import inspect
import logging
from typing import Any

from langchain_core.tools import StructuredTool

from regnexe.marketplace.capability import CapabilityDescriptor, CapabilityType, SkillSpec
from regnexe.marketplace.plugin import PluginDescriptor
from regnexe.plugin.decorators import (
    _PLUGIN_META_ATTR,
    _SKILL_META_ATTR,
    _SUBAGENT_META_ATTR,
    _TOOL_META_ATTR,
)

logger = logging.getLogger("regnexe.marketplace")


class AnnotationPluginLoader:
    """Turns a decorated class instance into a :class:`PluginDescriptor`.

    Dispatches on whichever class-level decorator is present:

    - ``@plugin``: ``@agent_tool`` methods become MCP_TOOL capabilities, and nested
      ``@agent_skill`` / ``@agent_subagent`` inner classes become SKILL / SUB_AGENT ones, all
      id'd ``"<plugin_id>.<name>"`` under one plugin.
    - ``@agent_skill`` / ``@agent_subagent`` standalone: its own single-capability plugin,
      ``capability_id == plugin_id ==`` the decorator's ``id``.
    """

    def load(self, instance: object) -> PluginDescriptor:
        cls = type(instance)
        plugin_meta = getattr(cls, _PLUGIN_META_ATTR, None)
        if plugin_meta is not None:
            return self._load_plugin(plugin_meta, instance, cls)

        skill_meta = getattr(cls, _SKILL_META_ATTR, None)
        if skill_meta is not None:
            cap = self._skill_capability(skill_meta["id"], skill_meta["id"], skill_meta)
            return self._single(
                skill_meta["id"], skill_meta["description"], skill_meta["tags"], cap
            )

        subagent_meta = getattr(cls, _SUBAGENT_META_ATTR, None)
        if subagent_meta is not None:
            cap = self._subagent_capability(
                subagent_meta["id"], subagent_meta["id"], subagent_meta, instance, cls
            )
            return self._single(
                subagent_meta["id"], subagent_meta["description"], subagent_meta["tags"], cap
            )

        raise ValueError(
            f"{cls.__name__} must be decorated with @plugin, @agent_skill, or @agent_subagent"
        )

    # ------------------------------------------------------------------ internals

    def _load_plugin(self, meta: dict, instance: object, cls: type) -> PluginDescriptor:
        plugin_id = meta["id"]
        caps: list[CapabilityDescriptor] = []
        for method_name, bound, tool_meta in self._scan_tool_methods(instance, cls):
            caps.append(
                CapabilityDescriptor(
                    capability_id=f"{plugin_id}.{method_name}",
                    plugin_id=plugin_id,
                    type=CapabilityType.MCP_TOOL,
                    tags=tool_meta["tags"],
                    tool=StructuredTool.from_function(
                        func=bound,
                        name=method_name,
                        description=tool_meta["description"],
                    ),
                )
            )
        for _, nested in inspect.getmembers(cls, predicate=inspect.isclass):
            nested_skill = getattr(nested, _SKILL_META_ATTR, None)
            if nested_skill is not None:
                caps.append(
                    self._skill_capability(
                        f"{plugin_id}.{nested_skill['id']}", plugin_id, nested_skill
                    )
                )
                continue
            nested_subagent = getattr(nested, _SUBAGENT_META_ATTR, None)
            if nested_subagent is not None:
                # no-arg construction, like Java's reflective newInstance()
                caps.append(
                    self._subagent_capability(
                        f"{plugin_id}.{nested_subagent['id']}",
                        plugin_id,
                        nested_subagent,
                        nested(),
                        nested,
                    )
                )
        if not caps:
            logger.warning(
                "@plugin '%s' has no @agent_tool methods or nested skill/sub-agent classes -- skipped",
                plugin_id,
            )
        return PluginDescriptor(
            plugin_id=plugin_id,
            name=meta["name"] or plugin_id,
            version=meta["version"],
            description=meta["description"],
            tags=meta["tags"],
            capabilities=caps,
        )

    @staticmethod
    def _single(
        plugin_id: str, description: str, tags: list[str], cap: CapabilityDescriptor
    ) -> PluginDescriptor:
        return PluginDescriptor(
            plugin_id=plugin_id,
            version="1.0",
            name=cap.name,
            description=description,
            tags=tags,
            capabilities=[cap],
        )

    @staticmethod
    def _skill_capability(capability_id: str, plugin_id: str, meta: dict) -> CapabilityDescriptor:
        return CapabilityDescriptor(
            capability_id=capability_id,
            plugin_id=plugin_id,
            type=CapabilityType.SKILL,
            tags=meta["tags"],
            skill=SkillSpec(
                name=meta["id"],
                description=meta["description"],
                instructions=meta["system_prompt"],
                allowed_tools=list(meta["allowed_tools"]),
            ),
        )

    def _subagent_capability(
        self,
        capability_id: str,
        plugin_id: str,
        meta: dict,
        instance: object,
        cls: type,
    ) -> CapabilityDescriptor:
        sub_agent: dict[str, Any] = {
            "name": meta["id"],
            "description": meta["description"],
            "system_prompt": meta["system_prompt"],
            "tools": [
                StructuredTool.from_function(
                    func=bound, name=name, description=tool_meta["description"]
                )
                for name, bound, tool_meta in self._scan_tool_methods(instance, cls)
            ],
        }
        if meta["model"]:
            sub_agent["model"] = meta["model"]  # "vendor:model", resolved when the agent is built
        return CapabilityDescriptor(
            capability_id=capability_id,
            plugin_id=plugin_id,
            type=CapabilityType.SUB_AGENT,
            tags=meta["tags"],
            sub_agent=sub_agent,
        )

    @staticmethod
    def _scan_tool_methods(instance: object, cls: type) -> list[tuple[str, Any, dict]]:
        """Find @agent_tool-decorated methods on cls, bound to instance."""
        results = []
        for method_name, _ in inspect.getmembers(cls, predicate=inspect.isfunction):
            tool_meta = getattr(getattr(cls, method_name), _TOOL_META_ATTR, None)
            if tool_meta is not None:
                results.append((method_name, getattr(instance, method_name), tool_meta))
        return results
