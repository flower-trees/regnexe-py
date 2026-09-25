"""Shared parsing helpers for SKILL.md / AGENT.md / manifest files."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger("regnexe.marketplace")

_FRONTMATTER = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)(.*)\Z", re.DOTALL)


def split_frontmatter(content: str) -> tuple[dict[str, Any], str]:
    """Split ``---`` fenced YAML frontmatter from the markdown body.

    Returns ``({}, content)`` when there is no (valid) frontmatter, so a file missing its
    fences still yields its text as the body.
    """
    match = _FRONTMATTER.match(content)
    if not match:
        return {}, content.strip()
    try:
        data = yaml.safe_load(match.group(1))
    except yaml.YAMLError as exc:
        logger.warning("Invalid YAML frontmatter: %s", exc)
        return {}, match.group(2).strip()
    return (data if isinstance(data, dict) else {}), match.group(2).strip()


def read_yaml_mapping(path: Path) -> dict[str, Any]:
    """Parse a YAML (or JSON, a YAML subset) file into a dict; ``{}`` if missing or invalid."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        logger.warning("Failed to parse YAML '%s': %s", path, exc)
        return {}
    return data if isinstance(data, dict) else {}


def as_str(value: Any, default: str | None = None) -> str | None:
    if value is None:
        return default
    text = str(value).strip()
    return text if text else default


def as_str_list(value: Any) -> list[str]:
    """A YAML list, or a comma-separated string, as a list of non-blank strings."""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, str):
        return [p.strip() for p in value.split(",") if p.strip()]
    return []
