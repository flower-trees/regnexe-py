"""Load manifest-less, directly-editable skills from a dedicated ``skills/`` root."""

from __future__ import annotations

import logging
from pathlib import Path

from regnexe.marketplace.capability import CapabilityDescriptor, CapabilityType
from regnexe.marketplace.loader.skill_loader import SKILL_FILE, load_skill_spec
from regnexe.marketplace.plugin import PluginDescriptor

logger = logging.getLogger("regnexe.marketplace")


class FlatSkillLoader:
    """Loads Claude Code's "personal/project skill" layout::

        skills/
          my-skill/
            SKILL.md
            references/
            scripts/

    Each subdirectory becomes its own single-capability plugin: ``plugin_id`` is the directory
    name and ``capability_id`` is the same bare name. A ``"<plugin_id>.<name>"`` id would double
    up (``x.x``) because SKILL.md's ``name`` conventionally equals its directory name, and the
    model would never select that doubled id -- every natural-language selection would fail.

    This directory is read live and never copied into a version cache.
    """

    def load_all(self, skills_dir: Path) -> list[PluginDescriptor]:
        if not skills_dir.is_dir():
            logger.warning("Skills directory not found: %s", skills_dir)
            return []
        result = []
        for skill_dir in sorted(p for p in skills_dir.iterdir() if p.is_dir()):
            descriptor = self._load_one(skill_dir)
            if descriptor is not None:
                result.append(descriptor)
        return result

    @staticmethod
    def _load_one(skill_dir: Path) -> PluginDescriptor | None:
        if not (skill_dir / SKILL_FILE).is_file():
            logger.debug("Skipping directory (no %s): %s", SKILL_FILE, skill_dir)
            return None
        plugin_id = skill_dir.name
        try:
            spec = load_skill_spec(skill_dir)
        except (OSError, ValueError) as exc:
            logger.warning("Failed to load flat skill from %s: %s", skill_dir, exc)
            return None
        cap = CapabilityDescriptor(
            capability_id=plugin_id,
            plugin_id=plugin_id,
            type=CapabilityType.SKILL,
            skill=spec,
        )
        return PluginDescriptor(
            plugin_id=plugin_id,
            version="1.0",
            name=spec.name,
            description=spec.description,
            capabilities=[cap],
        )
