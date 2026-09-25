"""Wrap a command-line script as a LangChain tool (``tools/<name>.<ext>`` of a plugin)."""

from __future__ import annotations

import re
import shlex
import subprocess
import sys
from pathlib import Path

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

_EXECUTORS: dict[str, list[str]] = {
    "py": [sys.executable],
    "sh": ["bash"],
    "js": ["node"],
    "rb": ["ruby"],
}

_PYTHON_MAIN_GUARD = re.compile(r"""(?m)^\s*if\s+__name__\s*==\s*['"]__main__['"]\s*:""")

DEFAULT_TIMEOUT_SECONDS = 120


class ScriptArgs(BaseModel):
    # not named "args": that collides with pydantic/langchain's own attribute names
    arguments: str = Field(
        default="",
        description="The script's own command-line arguments, space-separated (quote a value "
        "that contains spaces). Not a shell: no pipes, redirects or variable expansion.",
    )


def supports(ext: str) -> bool:
    return ext.lower() in _EXECUTORS


def has_entrypoint(ext: str, content: str) -> bool:
    """Whether a script is runnable rather than a pure library module.

    Only Python is checked (``if __name__ == "__main__"``): registering a helper-only
    ``utils.py`` as a tool invites the model to call it like a shell and get silent no-ops.
    """
    if ext.lower() != "py":
        return True
    return bool(_PYTHON_MAIN_GUARD.search(content))


def make_script_tool(
    name: str,
    script: Path,
    work_dir: Path,
    description: str | None = None,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
) -> StructuredTool:
    """A tool taking one ``arguments`` string (the script's own CLI arguments, shell-quoted),
    run in place with ``work_dir`` as cwd so sibling files and relative imports resolve."""
    ext = script.suffix.lstrip(".").lower()
    executor = _EXECUTORS.get(ext)
    if executor is None:
        raise ValueError(f"Unsupported script type: {ext!r}")

    def run(arguments: str = "") -> str:
        try:
            argv = [*executor, str(script), *shlex.split(arguments or "")]
            proc = subprocess.run(
                argv, cwd=work_dir, capture_output=True, text=True, timeout=timeout, check=False
            )
        except subprocess.TimeoutExpired:
            return f"Error: script '{name}' timed out after {timeout}s"
        except (OSError, ValueError) as exc:
            return f"Error: could not run script '{name}': {exc}"
        output = proc.stdout
        if proc.returncode != 0:
            output += f"\n[exit code {proc.returncode}]\n{proc.stderr}"
        return output.strip() or "(no output)"

    return StructuredTool.from_function(
        func=run,
        name=name,
        args_schema=ScriptArgs,
        description=description or f"[script] Run the bundled '{name}' command-line script.",
    )
