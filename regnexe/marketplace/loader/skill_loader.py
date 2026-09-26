"""Read a skill directory (``SKILL.md`` + bundled files) into a :class:`SkillSpec`."""

from __future__ import annotations

import logging
from pathlib import Path

from regnexe.marketplace.capability import SkillSpec
from regnexe.marketplace.loader.frontmatter import as_str, as_str_list, split_frontmatter

logger = logging.getLogger("regnexe.marketplace")

SKILL_FILE = "SKILL.md"


def load_skill_spec(skill_dir: str | Path) -> SkillSpec:
    """Parse ``<skill_dir>/SKILL.md``.

    ``name`` falls back to the directory name when the frontmatter has none (most often
    because the file is missing its ``---`` fences), so the skill stays findable. Only the
    body and metadata are read here; ``references/``, ``scripts/`` and other bundled files
    are left on disk for the model to open on demand.

    Raises:
        FileNotFoundError: no SKILL.md in ``skill_dir``.
    """
    directory = Path(skill_dir).resolve()
    skill_md = directory / SKILL_FILE
    if not skill_md.is_file():
        raise FileNotFoundError(f"{SKILL_FILE} not found in: {directory}")

    frontmatter, body = split_frontmatter(skill_md.read_text(encoding="utf-8"))
    name = as_str(frontmatter.get("name"), directory.name)
    description = as_str(frontmatter.get("description"), "")
    if not description:
        logger.warning(
            "Skill '%s' (%s) has no description; the agent runtime will not list it.",
            name,
            directory,
        )
    metadata = frontmatter.get("metadata")
    return SkillSpec(
        name=name,
        description=description,
        instructions=body,
        path=str(directory),
        allowed_tools=as_str_list(
            frontmatter.get("allowed-tools", frontmatter.get("allowed_tools"))
        ),
        license=as_str(frontmatter.get("license")),
        metadata=metadata if isinstance(metadata, dict) else None,
    )


def read_skill_instructions(spec: SkillSpec) -> str:
    """Current SKILL.md body -- re-read from disk so live edits are picked up; falls back to
    the text captured at load time (or to code-defined instructions)."""
    if spec.path:
        try:
            _, body = split_frontmatter((Path(spec.path) / SKILL_FILE).read_text(encoding="utf-8"))
            return body
        except OSError:
            pass
    return spec.instructions
