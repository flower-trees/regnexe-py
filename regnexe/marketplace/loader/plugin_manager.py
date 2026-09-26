"""Accumulate plugin sources, then install them into a marketplace in one pass."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from langchain_core.tools import BaseTool

from regnexe.marketplace.capability import CapabilityDescriptor, CapabilityType, SkillSpec
from regnexe.marketplace.loader.annotation_loader import AnnotationPluginLoader
from regnexe.marketplace.loader.flat_skill_loader import FlatSkillLoader
from regnexe.marketplace.loader.manifest_loader import ManifestPluginLoader
from regnexe.marketplace.marketplace import PluginConflictError
from regnexe.marketplace.plugin import PluginDescriptor

if TYPE_CHECKING:
    from regnexe.marketplace.marketplace import Marketplace

logger = logging.getLogger("regnexe.marketplace")


class PluginManager(Protocol):
    def install_to(self, marketplace: Marketplace) -> None: ...


class DefaultPluginManager:
    """Default :class:`PluginManager`.

    Accumulates sources with the fluent ``add_*`` / ``register*`` methods, then installs them
    when :meth:`install_to` runs (normally via ``marketplace.load(manager)``). Discovery is
    delegated to three single-purpose loaders so each on-disk convention evolves on its own:

    - :class:`ManifestPluginLoader` -- :meth:`add_directory` (a parent directory of plugin
      bundles) and :meth:`add_plugin_directory` (one already-resolved plugin directory, e.g. a
      ``cache/<plugin-id>/<hash>/`` path).
    - :class:`FlatSkillLoader` -- :meth:`add_skills_directory` (``skills/<name>/SKILL.md``,
      no manifest).
    - :class:`AnnotationPluginLoader` -- :meth:`register` (decorated instances).

    Sources install in the order given; the first plugin/capability id registered wins and a
    later clash is skipped with a warning rather than aborting the whole load. So
    ``add_directory(project).add_directory(user)`` gives project plugins priority.
    """

    def __init__(self) -> None:
        self._manifest_loader = ManifestPluginLoader()
        self._flat_skill_loader = FlatSkillLoader()
        self._annotation_loader = AnnotationPluginLoader()
        # (kind, payload) in call order, so install order matches the order of the calls
        self._sources: list[tuple[str, Any]] = []

    # ------------------------------------------------------------------ fluent configuration

    def add_directory(self, directory: str | Path) -> DefaultPluginManager:
        """A parent directory whose subdirectories are manifest-based plugin bundles."""
        self._sources.append(("directory", Path(directory).expanduser()))
        return self

    def add_plugin_directory(self, directory: str | Path) -> DefaultPluginManager:
        """One plugin directory that carries its own manifest (no subdirectory enumeration)."""
        self._sources.append(("plugin_directory", Path(directory).expanduser()))
        return self

    def add_skills_directory(self, directory: str | Path) -> DefaultPluginManager:
        """A root of manifest-less skills (``<root>/<name>/SKILL.md``), read live."""
        self._sources.append(("skills_directory", Path(directory).expanduser()))
        return self

    def register(self, instance: object) -> DefaultPluginManager:
        """A ``@plugin`` / ``@agent_skill`` / ``@agent_subagent`` decorated instance."""
        self._sources.append(("instance", instance))
        return self

    def register_descriptor(self, plugin: PluginDescriptor) -> DefaultPluginManager:
        self._sources.append(("descriptor", plugin))
        return self

    def register_tool(self, tool: BaseTool, tags: list[str] | None = None) -> DefaultPluginManager:
        """A pre-built tool as its own single-capability plugin (``capability_id == tool.name``)."""
        self._sources.append(("tool", (tool, tags or [])))
        return self

    def register_skill(
        self, skill: SkillSpec, tags: list[str] | None = None
    ) -> DefaultPluginManager:
        """A code-defined skill as its own single-capability plugin (``capability_id == name``)."""
        self._sources.append(("skill", (skill, tags or [])))
        return self

    def register_subagent(
        self,
        capability_id: str,
        sub_agent: dict[str, Any],
        tags: list[str] | None = None,
        name: str | None = None,
        description: str | None = None,
    ) -> DefaultPluginManager:
        """A deepagents SubAgent dict as its own plugin (``plugin_id`` = first dot-segment of
        ``capability_id``)."""
        self._sources.append(
            ("subagent", (capability_id, sub_agent, tags or [], name, description))
        )
        return self

    # ------------------------------------------------------------------ install

    def install_to(self, marketplace: Marketplace) -> None:
        for kind, payload in self._sources:
            if kind == "directory":
                self._install_manifest_directory(payload, marketplace)
            elif kind == "plugin_directory":
                self._install_plugin_directory(payload, marketplace)
            elif kind == "skills_directory":
                for descriptor in self._flat_skill_loader.load_all(payload):
                    self._install_catching(descriptor, marketplace)
            elif kind == "instance":
                self._install_catching(self._annotation_loader.load(payload), marketplace)
            elif kind == "descriptor":
                self._install_catching(payload, marketplace)
            elif kind == "tool":
                self._install_tool(*payload, marketplace)
            elif kind == "skill":
                self._install_skill(*payload, marketplace)
            elif kind == "subagent":
                self._install_subagent(*payload, marketplace)

    def _install_manifest_directory(self, base: Path, marketplace: Marketplace) -> None:
        if not base.is_dir():
            logger.warning("Plugin directory not found: %s", base)
            return
        for plugin_dir in sorted(p for p in base.iterdir() if p.is_dir()):
            manifest = self._manifest_loader.load_manifest(plugin_dir)
            if manifest is None:
                logger.debug(
                    "Skipping directory (no plugin.yaml / .claude-plugin/plugin.json): %s",
                    plugin_dir,
                )
                continue
            descriptor = self._manifest_loader.load(plugin_dir, manifest)
            if descriptor is not None:
                self._install_catching(descriptor, marketplace)

    def _install_plugin_directory(self, plugin_dir: Path, marketplace: Marketplace) -> None:
        """``plugin_dir`` itself carries the manifest. Typically a ``cache/<plugin-id>/<hash>/``
        path, whose leaf is a content hash -- so the id fallback (used only when the manifest
        declares no ``pluginId``) is the *parent* directory's name, the real plugin id."""
        if not plugin_dir.is_dir():
            logger.warning("Resolved plugin directory not found: %s", plugin_dir)
            return
        manifest = self._manifest_loader.load_manifest(plugin_dir)
        if manifest is None:
            logger.warning("Resolved plugin directory has no manifest, skipping: %s", plugin_dir)
            return
        id_fallback = plugin_dir.resolve().parent.name or plugin_dir.name
        descriptor = self._manifest_loader.load(plugin_dir, manifest, id_fallback)
        if descriptor is not None:
            self._install_catching(descriptor, marketplace)

    @staticmethod
    def _install_catching(descriptor: PluginDescriptor, marketplace: Marketplace) -> None:
        try:
            marketplace.install(descriptor)
        except PluginConflictError as exc:
            logger.warning("Skipping plugin '%s': %s", descriptor.plugin_id, exc)
            return
        logger.info(
            "Installed plugin '%s' with %d capabilities",
            descriptor.plugin_id,
            len(descriptor.capabilities),
        )

    @staticmethod
    def _install_single(
        marketplace: Marketplace,
        plugin_id: str,
        description: str,
        cap: CapabilityDescriptor,
    ) -> None:
        marketplace.install(
            PluginDescriptor(
                plugin_id=plugin_id,
                name=cap.name or plugin_id,
                version="1.0",
                description=description,
                capabilities=[cap],
            )
        )

    def _install_tool(self, tool: BaseTool, tags: list[str], marketplace: Marketplace) -> None:
        name = _require_name(tool.name, "tool")
        self._install_single(
            marketplace,
            name,
            tool.description,
            CapabilityDescriptor(
                capability_id=name,
                plugin_id=name,
                type=CapabilityType.MCP_TOOL,
                tags=tags,
                tool=tool,
            ),
        )

    def _install_skill(self, skill: SkillSpec, tags: list[str], marketplace: Marketplace) -> None:
        name = _require_name(skill.name, "skill")
        self._install_single(
            marketplace,
            name,
            skill.description,
            CapabilityDescriptor(
                capability_id=name,
                plugin_id=name,
                type=CapabilityType.SKILL,
                tags=tags,
                skill=skill,
            ),
        )

    def _install_subagent(
        self,
        capability_id: str,
        sub_agent: dict[str, Any],
        tags: list[str],
        name: str | None,
        description: str | None,
        marketplace: Marketplace,
    ) -> None:
        capability_id = _require_name(capability_id, "sub-agent capability_id")
        plugin_id = capability_id.split(".")[0]
        cap = CapabilityDescriptor(
            capability_id=capability_id,
            plugin_id=plugin_id,
            type=CapabilityType.SUB_AGENT,
            name=name or sub_agent.get("name", capability_id),
            description=description or sub_agent.get("description", ""),
            tags=tags,
            sub_agent=sub_agent,
        )
        self._install_single(marketplace, plugin_id, cap.description, cap)


def _require_name(name: str | None, kind: str) -> str:
    if not name or not name.strip():
        raise ValueError(f"{kind} name must not be blank -- it becomes the capability id.")
    return name
