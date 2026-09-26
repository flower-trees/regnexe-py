"""Wire skills into deepagents' native skills mechanism.

deepagents lists skills in the system prompt (name + description) and the model reads
``SKILL.md`` and any bundled files on demand through the agent's *backend*. That makes the
backend the crux:

- **Disk skills** (``SKILL.md`` directories from plugins / skills directories) are handed to
  deepagents as *real absolute paths*, so a shell-capable backend can also run their bundled
  scripts. That needs a disk-capable backend with ``virtual_mode=False`` -- configured
  explicitly via ``with_backend()`` / ``with_local_workspace()``, never implicitly, because
  it lets the agent touch the local filesystem (and, with a shell backend, run commands).
  Without one, deepagents' default in-memory backend silently finds no skills, so we fail at
  build time with a clear message instead.
- **Code-defined skills** (``@agent_skill`` / ``with_skill``) have no directory. They are
  exposed as virtual ``SKILL.md`` files under ``/regnexe/skills/`` in the agent's in-memory
  state, so they work with no disk access at all.
"""

from __future__ import annotations

import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from regnexe.marketplace.capability import CapabilityDescriptor
from regnexe.marketplace.loader.skill_loader import SKILL_FILE

VIRTUAL_SKILLS_ROOT = "/regnexe/skills/"


class BackendConfigError(ValueError):
    """The registered skills cannot work with the configured backend."""


@dataclass
class SkillWiring:
    """What ``create_deep_agent`` needs to expose the registered skills."""

    sources: list[str | tuple[str, str]] = field(default_factory=list)
    backend: Any | None = None
    files: dict[str, Any] = field(default_factory=dict)  # injected into every invocation's state
    _staging: tempfile.TemporaryDirectory | None = None  # keeps staged symlinks alive


def wire_skills(skills: list[CapabilityDescriptor], backend: Any | None) -> SkillWiring:
    """Build the sources / backend / virtual files for the enabled SKILL capabilities."""
    from deepagents.backends import CompositeBackend, StateBackend

    disk = [c for c in skills if c.skill is not None and c.skill.path]
    code = [c for c in skills if c.skill is not None and not c.skill.path]
    wiring = SkillWiring(backend=backend)

    if disk:
        _require_disk_backend(backend, disk)
        wiring._staging = tempfile.TemporaryDirectory(prefix="regnexe-skills-")
        wiring.sources.extend(_disk_sources(disk, Path(wiring._staging.name)))

    if code:
        in_memory = backend is None or isinstance(backend, StateBackend)
        if not in_memory:
            # Route the virtual root to state; a route strips its prefix, so state keys
            # are relative to it. (A plain in-memory backend has no route to strip.)
            wiring.backend = CompositeBackend(
                default=backend, routes={VIRTUAL_SKILLS_ROOT: StateBackend()}
            )
        wiring.sources.append((VIRTUAL_SKILLS_ROOT, "Regnexe"))
        wiring.files = _virtual_skill_files(code, key_prefix="/regnexe/skills" if in_memory else "")
    return wiring


# ---------------------------------------------------------------------------- backend check


def _require_disk_backend(backend: Any | None, disk: list[CapabilityDescriptor]) -> None:
    from deepagents.backends import CompositeBackend, FilesystemBackend, StateBackend

    target = backend.default if isinstance(backend, CompositeBackend) else backend
    listed = ", ".join(c.skill.name for c in disk[:3]) + (" ..." if len(disk) > 3 else "")
    hint = (
        "Skills loaded from disk need a disk-capable backend so the agent can read them "
        "(and run their bundled scripts). Use\n"
        "    builder.with_local_workspace(root_dir)               # read files + run scripts\n"
        "    builder.with_local_workspace(root_dir, shell=False)  # read files only, scripts cannot run\n"
        "or pass your own backend with builder.with_backend(...). These give the agent access "
        "to the local filesystem; combine with with_interrupt_on(...) to require approval."
    )
    if target is None or isinstance(target, StateBackend):
        raise BackendConfigError(
            f"Disk skills registered ({listed}) but no disk-capable backend is configured.\n{hint}"
        )
    if isinstance(target, FilesystemBackend) and target.virtual_mode:
        raise BackendConfigError(
            f"Disk skills registered ({listed}) but the filesystem backend uses virtual_mode=True, "
            f"which cannot address real skill paths.\n{hint}\n(virtual_mode=False is required.)"
        )


# ---------------------------------------------------------------------------- disk skills


def _disk_sources(
    disk: list[CapabilityDescriptor], staging_root: Path
) -> list[str | tuple[str, str]]:
    """One deepagents source per skills directory.

    A source is a *directory scanned for skill subdirectories*, so a directory holding a skill
    we must not expose (its plugin is disabled, or lost an id clash) cannot be used as-is; that
    case gets a staging directory of symlinks to just the enabled skills.
    """
    by_parent: dict[Path, list[CapabilityDescriptor]] = {}
    for cap in disk:
        by_parent.setdefault(Path(cap.skill.path).parent, []).append(cap)

    sources: list[str | tuple[str, str]] = []
    for index, (parent, caps) in enumerate(sorted(by_parent.items(), key=lambda kv: str(kv[0]))):
        wanted = {Path(c.skill.path) for c in caps}
        on_disk = (
            {p for p in parent.iterdir() if (p / SKILL_FILE).is_file()}
            if parent.is_dir()
            else wanted
        )
        # display label: the plugin id when the directory belongs to one plugin, else a
        # name derived from where it lives (a flat skills root is one plugin per skill)
        plugin_ids = {c.plugin_id for c in caps}
        label = (
            next(iter(plugin_ids))
            if len(plugin_ids) == 1
            else (parent.parent.name.lstrip(".") or parent.name)
        )
        if on_disk <= wanted:
            path = str(parent)
        else:
            stage = staging_root / str(index)
            stage.mkdir()
            for skill_dir in sorted(wanted):
                (stage / skill_dir.name).symlink_to(skill_dir, target_is_directory=True)
            path = str(stage)
        sources.append((path, label))
    return sources


# ---------------------------------------------------------------------------- code skills


def slugify(name: str) -> str:
    """deepagents wants lowercase alphanumerics and single hyphens (and the directory name
    must equal the skill name)."""
    return re.sub(r"[\W_]+", "-", name.lower()).strip("-")


def render_skill_md(
    name: str, description: str, instructions: str, allowed_tools: list[str]
) -> str:
    frontmatter: dict[str, Any] = {"name": name, "description": description or name}
    if allowed_tools:
        frontmatter["allowed-tools"] = list(allowed_tools)
    header = yaml.safe_dump(
        frontmatter, sort_keys=False, allow_unicode=True, default_flow_style=False
    )
    return f"---\n{header}---\n\n{instructions}\n"


def _virtual_skill_files(code: list[CapabilityDescriptor], key_prefix: str) -> dict[str, Any]:
    from deepagents.backends.utils import create_file_data

    files: dict[str, Any] = {}
    slugs: dict[str, str] = {}
    for cap in code:
        spec = cap.skill
        slug = slugify(spec.name)
        if not slug:
            raise BackendConfigError(f"Skill name {spec.name!r} has no usable characters.")
        if slug in slugs:
            raise BackendConfigError(
                f"Code-defined skills {slugs[slug]!r} and {cap.capability_id!r} both map to the "
                f"virtual skill name {slug!r}; rename one."
            )
        slugs[slug] = cap.capability_id
        files[f"{key_prefix}/{slug}/{SKILL_FILE}"] = create_file_data(
            render_skill_md(slug, spec.description, spec.instructions, spec.allowed_tools)
        )
    return files
