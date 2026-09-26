"""Load one manifest-based plugin from a directory."""

from __future__ import annotations

import logging
from pathlib import Path

from regnexe.marketplace.capability import CapabilityDescriptor, CapabilityType
from regnexe.marketplace.loader import script_tool
from regnexe.marketplace.loader.frontmatter import as_str, as_str_list, read_yaml_mapping
from regnexe.marketplace.loader.skill_loader import load_skill_spec
from regnexe.marketplace.loader.subagent_loader import load_subagent_spec
from regnexe.marketplace.plugin import PluginDescriptor, PluginManifest

logger = logging.getLogger("regnexe.marketplace")


class ManifestPluginLoader:
    """Loads a single plugin directory::

        <plugin_dir>/
          plugin.yaml            # pluginId, name, description, tags, version
          .claude-plugin/
            plugin.json          # Claude Code manifest, used when plugin.yaml is absent
          tools/
            get_weather.py       # script tool (subprocess); optional get_weather.yaml sidecar
          skills/
            travel-advisor/      # SKILL.md layout
          subagents/
            data-analyst/        # AGENT.md layout

    A directory with no manifest is the caller's problem to skip; see
    :class:`FlatSkillLoader` for the separate, manifest-less ``skills/`` convention.
    """

    def load_manifest(self, plugin_dir: Path) -> PluginManifest | None:
        """``plugin.yaml`` (native) takes priority over ``.claude-plugin/plugin.json``.

        Returns None when neither exists. ``plugin.json`` is parsed as YAML (a JSON superset).
        """
        native = plugin_dir / "plugin.yaml"
        if native.is_file():
            return self._to_manifest(read_yaml_mapping(native))
        claude = plugin_dir / ".claude-plugin" / "plugin.json"
        if claude.is_file():
            return self._to_manifest(read_yaml_mapping(claude))
        return None

    @staticmethod
    def _to_manifest(raw: dict) -> PluginManifest:
        # Claude Code's plugin.json says "keywords", native plugin.yaml says "tags".
        tags = as_str_list(raw.get("tags")) or as_str_list(raw.get("keywords"))
        return PluginManifest(
            plugin_id=as_str(raw.get("pluginId")),
            name=as_str(raw.get("name")),
            version=as_str(raw.get("version")),
            description=as_str(raw.get("description")),
            tags=tags,
        )

    def load(
        self, plugin_dir: Path, manifest: PluginManifest, id_fallback: str | None = None
    ) -> PluginDescriptor | None:
        """Build the descriptor, falling back to ``id_fallback`` (default: the directory's own
        name) when the manifest declares no ``pluginId``.

        Pass ``id_fallback`` explicitly for ``cache/<plugin-id>/<hash>/`` directories, where
        the leaf is a content hash, not an id -- Claude Code's plugin.json usually declares
        only ``name``, so a hash fallback would register the plugin under the wrong id.

        Returns None when tools/, skills/ and subagents/ yield nothing loadable.
        """
        plugin_id = manifest.plugin_id or id_fallback or plugin_dir.name
        caps = [
            *self._load_tools(plugin_id, plugin_dir),
            *self._load_skills(plugin_id, plugin_dir),
            *self._load_subagents(plugin_id, plugin_dir),
        ]
        if not caps:
            logger.warning("Plugin '%s' has no loadable capabilities -- skipped", plugin_id)
            return None
        return PluginDescriptor(
            plugin_id=plugin_id,
            name=manifest.name or plugin_id,
            version=manifest.version or "1.0",
            description=manifest.description or "",
            tags=manifest.tags,
            capabilities=caps,
            metadata={"path": str(plugin_dir.resolve())},
        )

    # ------------------------------------------------------------ tools/ skills/ subagents/

    def _load_tools(self, plugin_id: str, plugin_dir: Path) -> list[CapabilityDescriptor]:
        tools_dir = plugin_dir / "tools"
        if not tools_dir.is_dir():
            return []
        caps: list[CapabilityDescriptor] = []
        for script in sorted(p for p in tools_dir.iterdir() if p.is_file()):
            if script.suffix.lower() in (".yaml", ".yml"):
                continue
            ext = script.suffix.lstrip(".").lower()
            if not ext or not script_tool.supports(ext):
                logger.debug("Unsupported script type, skipping: %s", script.name)
                continue
            tool_name = script.stem
            try:
                if not script_tool.has_entrypoint(ext, script.read_text(encoding="utf-8")):
                    logger.debug("Skipping library-only script (no entrypoint): %s", script.name)
                    continue
                sidecar = tools_dir / f"{tool_name}.yaml"
                meta = read_yaml_mapping(sidecar) if sidecar.is_file() else {}
                tool = script_tool.make_script_tool(
                    tool_name,
                    script.resolve(),
                    plugin_dir.resolve(),
                    description=as_str(meta.get("description"), f"Execute script: {tool_name}"),
                )
                caps.append(
                    CapabilityDescriptor(
                        capability_id=f"{plugin_id}.{tool_name}",
                        plugin_id=plugin_id,
                        type=CapabilityType.MCP_TOOL,
                        tags=as_str_list(meta.get("tags")),
                        tool=tool,
                    )
                )
            except (OSError, ValueError) as exc:
                logger.warning(
                    "Failed to load tool '%s' in plugin '%s': %s", tool_name, plugin_id, exc
                )
        return caps

    def _load_skills(self, plugin_id: str, plugin_dir: Path) -> list[CapabilityDescriptor]:
        skills_dir = plugin_dir / "skills"
        if not skills_dir.is_dir():
            return []
        caps: list[CapabilityDescriptor] = []
        for skill_dir in sorted(p for p in skills_dir.iterdir() if p.is_dir()):
            try:
                spec = load_skill_spec(skill_dir)
            except (OSError, ValueError) as exc:
                logger.warning(
                    "Failed to load skill '%s' in plugin '%s': %s", skill_dir.name, plugin_id, exc
                )
                continue
            caps.append(
                CapabilityDescriptor(
                    capability_id=f"{plugin_id}.{spec.name}",
                    plugin_id=plugin_id,
                    type=CapabilityType.SKILL,
                    skill=spec,
                )
            )
        return caps

    def _load_subagents(self, plugin_id: str, plugin_dir: Path) -> list[CapabilityDescriptor]:
        agents_dir = plugin_dir / "subagents"
        if not agents_dir.is_dir():
            return []
        caps: list[CapabilityDescriptor] = []
        for agent_dir in sorted(p for p in agents_dir.iterdir() if p.is_dir()):
            try:
                spec = load_subagent_spec(agent_dir)
            except (OSError, ValueError) as exc:
                logger.warning(
                    "Failed to load subagent '%s' in plugin '%s': %s",
                    agent_dir.name,
                    plugin_id,
                    exc,
                )
                continue
            caps.append(
                CapabilityDescriptor(
                    capability_id=f"{plugin_id}.{spec['name']}",
                    plugin_id=plugin_id,
                    type=CapabilityType.SUB_AGENT,
                    sub_agent=spec,
                )
            )
        return caps
