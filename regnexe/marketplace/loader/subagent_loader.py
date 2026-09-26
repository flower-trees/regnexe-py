"""Read a sub-agent directory (``AGENT.md``) into a deepagents SubAgent dict."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from regnexe.marketplace.loader.frontmatter import as_str, as_str_list, split_frontmatter

logger = logging.getLogger("regnexe.marketplace")

AGENT_FILE = "AGENT.md"


def load_subagent_spec(agent_dir: str | Path) -> dict[str, Any]:
    """Parse ``<agent_dir>/AGENT.md``::

        ---
        name: data-analyst
        description: Analyses tabular data
        model: aliyun:qwen-plus     # optional "vendor:model"; omitted -> inherit the parent's
        tools: [get_weather]        # optional names of marketplace tools to share
        ---
        <system prompt body>

    ``tools`` stay as strings and are resolved against the marketplace when the agent is
    built, so plugins can be loaded in any order.

    Raises:
        FileNotFoundError: no AGENT.md in ``agent_dir``.
    """
    directory = Path(agent_dir).resolve()
    agent_md = directory / AGENT_FILE
    if not agent_md.is_file():
        raise FileNotFoundError(f"{AGENT_FILE} not found in: {directory}")

    frontmatter, body = split_frontmatter(agent_md.read_text(encoding="utf-8"))
    if frontmatter.get("skills"):
        logger.warning(
            "Sub-agent '%s': the 'skills' frontmatter field is not supported and is ignored.",
            directory.name,
        )
    spec: dict[str, Any] = {
        "name": as_str(frontmatter.get("name"), directory.name),
        "description": as_str(frontmatter.get("description"), ""),
        "system_prompt": body,
        "tools": as_str_list(frontmatter.get("tools")),
    }
    model = as_str(frontmatter.get("model"))
    if model:
        spec["model"] = model
    return spec
