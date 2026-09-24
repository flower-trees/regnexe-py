"""SimpleMarketplace registration paths (decorators, tools, skills, sub-agents, files)."""

from __future__ import annotations

from pathlib import Path

import pytest

from regnexe import RegnexeAgentBuilder, agent_skill, agent_subagent, agent_tool, plugin
from regnexe.market.simple_marketplace import SimpleMarketplace
from regnexe.plugin.enums import CapabilityType
from tests.conftest import ScriptedChatModel, ai


@plugin(id="weather", name="Weather Plugin")
class WeatherPlugin:
    @agent_tool("Get today's weather", tags=["weather"])
    def get_weather(self, city: str) -> str:
        return "sunny"

    @agent_skill(
        id="advisor",
        description="Travel advice",
        system_prompt="Advise on travel.",
        allowed_tools=["weather.get_weather"],
    )
    class AdvisorSkill:
        pass


@agent_skill(id="solo_skill", description="A standalone skill", system_prompt="Do it.")
class SoloSkill:
    pass


@agent_subagent(id="solo_agent", description="A standalone sub-agent", system_prompt="Work.")
class SoloSubAgent:
    @agent_tool("Private tool")
    def private_tool(self, x: str) -> str:
        return x


def test_plugin_registers_tool_and_nested_skill():
    mp = SimpleMarketplace()
    mp.install_instance(WeatherPlugin())

    tool = mp.resolve("weather.get_weather")
    assert tool.type == CapabilityType.MCP_TOOL
    assert tool.plugin_id == "weather"
    assert tool.tags == ["weather"]
    assert tool.tool.name == "get_weather"

    skill = mp.resolve("weather.advisor")
    assert skill.type == CapabilityType.SKILL
    assert skill.plugin_id == "weather"
    assert skill.sub_agent["system_prompt"] == "Advise on travel."


def test_standalone_skill_and_subagent_use_their_id_as_capability_id():
    mp = SimpleMarketplace()
    mp.install_instance(SoloSkill())
    mp.install_instance(SoloSubAgent())

    assert mp.resolve("solo_skill").type == CapabilityType.SKILL
    sub = mp.resolve("solo_agent")
    assert sub.type == CapabilityType.SUB_AGENT
    assert [t.name for t in sub.sub_agent["tools"]] == ["private_tool"]
    # private tools never become top-level capabilities
    assert all(c.name != "private_tool" for c in mp.search(""))


def test_undecorated_instance_is_rejected():
    with pytest.raises(ValueError, match="must be decorated"):
        SimpleMarketplace().install_instance(object())


def test_skill_agent_rejects_model_and_non_string_tools():
    mp = SimpleMarketplace()
    with pytest.raises(ValueError, match="model is not allowed"):
        mp.install_skill_agent("s", {"name": "s", "model": "x"})
    with pytest.raises(ValueError, match="must be str capability IDs"):
        mp.install_skill_agent("s", {"name": "s", "tools": [object()]})


def test_resolve_unknown_raises_keyerror():
    with pytest.raises(KeyError, match="Capability not found"):
        SimpleMarketplace().resolve("nope")


def test_split_by_type():
    mp = SimpleMarketplace()
    mp.install_instance(WeatherPlugin())
    mp.install_instance(SoloSubAgent())
    mp.install_skill("docs.reader", "reader", "Reads docs", "/tmp/skills/reader")

    tools, skill_paths, subagents = mp.split_by_type(mp.search(""))

    assert [t.name for t in tools] == ["get_weather"]
    assert skill_paths == ["/tmp/skills/reader"]
    assert {s["name"] for s in subagents} == {"advisor", "solo_agent"}


async def test_skill_tool_ids_resolved_at_first_run(recorder):
    agent = (
        RegnexeAgentBuilder()
        .with_model(ScriptedChatModel(responses=[ai("ok")]))
        .with_plugin(WeatherPlugin())
        .build()
    )

    result = await agent.ainvoke("hi")

    assert result.status == "completed"


async def test_skill_with_unknown_tool_id_fails_at_first_run():
    agent = (
        RegnexeAgentBuilder()
        .with_model(ScriptedChatModel(responses=[ai("ok")]))
        .with_skill("s", {"name": "s", "description": "d", "system_prompt": "p",
                          "tools": ["missing.tool"]})
        .build()
    )

    with pytest.raises(ValueError, match="not found in marketplace"):
        await agent.ainvoke("hi")


def test_builder_requires_a_model():
    with pytest.raises(ValueError, match="No model configured"):
        RegnexeAgentBuilder().build()


# ---------------------------------------------------------------- file loading (0.1.x behavior)


def _write_skill(root: Path, dirname: str, name: str, body: str = "Do the thing.") -> Path:
    d = root / dirname
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {name} skill\n---\n{body}\n", encoding="utf-8"
    )
    return d


def test_directory_loading_turns_skill_md_into_skill_subagent(tmp_path):
    _write_skill(tmp_path, "translation", "translator", "Translate text.")

    mp = SimpleMarketplace()
    mp.install_from_file(str(tmp_path))

    (cap,) = mp.search("")
    assert cap.type == CapabilityType.SKILL
    assert cap.name == "translator"
    assert cap.sub_agent["system_prompt"] == "Translate text."


def test_skill_md_without_name_is_ignored(tmp_path):
    d = tmp_path / "nameless"
    d.mkdir()
    (d / "SKILL.md").write_text("---\ndescription: no name\n---\nbody\n", encoding="utf-8")

    mp = SimpleMarketplace()
    mp.install_from_file(str(tmp_path))

    assert mp.search("") == []
