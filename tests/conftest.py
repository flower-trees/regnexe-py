"""Shared test fixtures: a scripted chat model (no API key needed) and an event recorder."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import PrivateAttr

from regnexe.event.listener import AgentEventListener

GOLDEN_DIR = Path(__file__).parent / "golden"


class ScriptedChatModel(BaseChatModel):
    """Chat model that replays a fixed list of AIMessages, one per model call.

    ``bind_tools`` is a no-op returning ``self``: the script decides whether a turn
    calls a tool, so the tool schemas deepagents binds are irrelevant here.
    """

    responses: list[AIMessage]
    _next: int = PrivateAttr(default=0)
    _bound: list[str] = PrivateAttr(default_factory=list)

    @property
    def bound_tool_names(self) -> list[str]:
        """Names of the tools most recently bound to this model (what it can call)."""
        return list(self._bound)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: Any, **kwargs: Any) -> ScriptedChatModel:
        self._bound = [
            t["name"] if isinstance(t, dict) else getattr(t, "name", str(t)) for t in tools
        ]
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        if self._next >= len(self.responses):
            raise RuntimeError(
                f"ScriptedChatModel exhausted: call #{self._next + 1}, "
                f"only {len(self.responses)} scripted"
            )
        message = self.responses[self._next]
        self._next += 1
        return ChatResult(generations=[ChatGeneration(message=message)])


def tool_call(name: str, args: dict[str, Any], call_id: str) -> dict[str, Any]:
    return {"name": name, "args": args, "id": call_id, "type": "tool_call"}


def ai(text: str = "", *calls: dict[str, Any], **kwargs: Any) -> AIMessage:
    return AIMessage(content=text, tool_calls=list(calls), **kwargs)


class Recorder(AgentEventListener):
    """Collects every dispatched event as (event_type, name, data)."""

    def __init__(self) -> None:
        self.events: list[tuple[str, str, dict[str, Any]]] = []

    async def on_event(self, event_type: str, name: str, data: dict[str, Any]) -> None:
        self.events.append((event_type, name, data))

    def types(self) -> list[str]:
        return [e[0] for e in self.events]

    def of(self, event_type: str) -> list[tuple[str, str, dict[str, Any]]]:
        return [e for e in self.events if e[0] == event_type]

    def trace(self) -> list[dict[str, Any]]:
        """Normalized, run-independent view of the events, for golden-file comparison."""
        rows: list[dict[str, Any]] = []
        for event_type, name, data in self.events:
            row: dict[str, Any] = {"event": event_type, "name": name}
            if "capability_type" in data:
                row["capability_type"] = data["capability_type"]
            if data.get("nested_under"):
                row["nested_under"] = data["nested_under"]
            if event_type == "TOOL_RESULT":
                row["output"] = data.get("output")
            if event_type == "LLM_END":
                row["text"] = data.get("text")
            if event_type == "AGENT_COMPLETED":
                row["status"] = data.get("status")
            rows.append(row)
        return rows


def write_skill(
    root: Path,
    dirname: str,
    name: str | None = None,
    description: str = "A skill.",
    body: str = "Do the thing.",
    extra_frontmatter: str = "",
) -> Path:
    """Create ``<root>/<dirname>/SKILL.md`` and return the skill directory."""
    skill_dir = root / dirname
    skill_dir.mkdir(parents=True, exist_ok=True)
    name_line = f"name: {name}\n" if name is not None else ""
    (skill_dir / "SKILL.md").write_text(
        f"---\n{name_line}description: {description}\n{extra_frontmatter}---\n{body}\n",
        encoding="utf-8",
    )
    return skill_dir


def system_prompt_of(recorder: "Recorder", call: int = 0) -> str:
    """The system message text sent to the model on its ``call``-th LLM call."""
    messages = recorder.of("LLM_START")[call][2]["messages"]
    return " ".join(m["content"] for m in messages if m["role"] == "system")


@pytest.fixture
def recorder() -> Recorder:
    return Recorder()


@pytest.fixture
def check_golden():
    """Compare a trace with tests/golden/<name>.json.

    Set REGNEXE_UPDATE_GOLDEN=1 to (re)write the file instead of asserting. Golden
    files are recorded on the baseline dependency set; after a dependency upgrade the
    same traces must still match.
    """

    def _check(name: str, trace: list[dict[str, Any]]) -> None:
        path = GOLDEN_DIR / f"{name}.json"
        if os.environ.get("REGNEXE_UPDATE_GOLDEN") == "1":
            GOLDEN_DIR.mkdir(exist_ok=True)
            path.write_text(
                json.dumps(trace, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
            return
        assert path.exists(), f"missing golden file {path}; record with REGNEXE_UPDATE_GOLDEN=1"
        assert trace == json.loads(path.read_text(encoding="utf-8"))

    return _check
