"""SimpleMarketplace registration, conflicts, enable/disable and agent rebuilds."""

from __future__ import annotations

import pytest
from langchain_core.tools import StructuredTool

from regnexe import (
    RegnexeAgentBuilder,
    SimpleMarketplace,
    SkillSpec,
    agent_skill,
    agent_subagent,
    agent_tool,
    plugin,
)
from regnexe.marketplace import (
    CapabilityDescriptor,
    CapabilityType,
    PluginConflictError,
    PluginDescriptor,
)
from regnexe.marketplace.loader import DefaultPluginManager
from tests.conftest import ScriptedChatModel, ai, tool_call


@plugin(id="weather", name="Weather Plugin", version="2.0", tags=["w"])
class WeatherPlugin:
    @agent_tool("Get today's weather", tags=["weather"])
    def get_weather(self, city: str) -> str:
        return "sunny"

    @agent_skill(
        id="advisor",
        description="Travel advice",
        system_prompt="Advise on travel.",
        allowed_tools=["weather.get_weather"],
        tags=["travel"],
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


def _market(*instances) -> SimpleMarketplace:
    mp = SimpleMarketplace()
    manager = DefaultPluginManager()
    for instance in instances:
        manager.register(instance)
    mp.load(manager)
    return mp


def _tool_cap(plugin_id: str, name: str) -> CapabilityDescriptor:
    tool = StructuredTool.from_function(func=lambda: "ok", name=name, description=f"{name} tool")
    return CapabilityDescriptor(
        f"{plugin_id}.{name}", plugin_id, CapabilityType.MCP_TOOL, tool=tool
    )


# ---------------------------------------------------------------- decorated plugins


def test_plugin_registers_tool_and_nested_skill():
    mp = _market(WeatherPlugin())

    tool = mp.resolve("weather.get_weather")
    assert tool.type == CapabilityType.MCP_TOOL
    assert (tool.plugin_id, tool.tags, tool.tool.name) == ("weather", ["weather"], "get_weather")

    skill = mp.resolve("weather.advisor")
    assert skill.type == CapabilityType.SKILL
    assert skill.plugin_id == "weather"
    assert skill.tags == ["travel"]
    assert skill.skill == SkillSpec(
        name="advisor",
        description="Travel advice",
        instructions="Advise on travel.",
        allowed_tools=["weather.get_weather"],
    )

    (plugin_desc,) = mp.list_enabled()
    assert (plugin_desc.name, plugin_desc.version, plugin_desc.tags) == (
        "Weather Plugin",
        "2.0",
        ["w"],
    )


def test_standalone_skill_and_subagent_use_their_id_as_capability_id():
    mp = _market(SoloSkill(), SoloSubAgent())

    assert mp.resolve("solo_skill").type == CapabilityType.SKILL
    sub = mp.resolve("solo_agent")
    assert sub.type == CapabilityType.SUB_AGENT
    assert [t.name for t in sub.sub_agent["tools"]] == ["private_tool"]
    # private tools never become top-level capabilities
    assert all(c.name != "private_tool" for c in mp.search(""))


def test_subagent_model_string_is_kept_until_the_agent_is_built():
    @agent_subagent(id="modeled", description="d", system_prompt="p", model="aliyun:qwen-plus")
    class Modeled:
        pass

    mp = _market(Modeled())

    assert mp.resolve("modeled").sub_agent["model"] == "aliyun:qwen-plus"


def test_undecorated_instance_is_rejected():
    with pytest.raises(ValueError, match="must be decorated"):
        _market(object())


def test_resolve_unknown_raises_keyerror_and_find_returns_none():
    mp = SimpleMarketplace()

    assert mp.find("nope") is None
    with pytest.raises(KeyError, match="Capability not found"):
        mp.resolve("nope")


# ---------------------------------------------------------------- conflicts


def test_duplicate_capability_id_within_one_plugin_is_rejected():
    mp = SimpleMarketplace()
    plugin_desc = PluginDescriptor(
        plugin_id="bar",
        capabilities=[
            _tool_cap("bar", "foo"),
            CapabilityDescriptor(
                "bar.foo", "bar", CapabilityType.SKILL, skill=SkillSpec(name="foo")
            ),
        ],
    )

    with pytest.raises(PluginConflictError, match="bar.foo"):
        mp.install(plugin_desc)

    assert mp.list_enabled() == []  # nothing half-installed


def test_distinct_capability_ids_within_one_plugin_install():
    mp = SimpleMarketplace()

    mp.install(
        PluginDescriptor(
            plugin_id="bar", capabilities=[_tool_cap("bar", "foo"), _tool_cap("bar", "baz")]
        )
    )

    assert mp.find("bar.foo") is not None and mp.find("bar.baz") is not None


def test_duplicate_plugin_id_is_rejected():
    mp = SimpleMarketplace()
    mp.install(PluginDescriptor(plugin_id="bar", capabilities=[_tool_cap("bar", "foo")]))

    with pytest.raises(PluginConflictError, match="already installed"):
        mp.install(PluginDescriptor(plugin_id="bar", capabilities=[_tool_cap("bar", "other")]))


def test_capability_id_clash_across_plugins_is_rejected():
    mp = SimpleMarketplace()
    mp.install(PluginDescriptor(plugin_id="a", capabilities=[_tool_cap("x", "foo")]))

    with pytest.raises(PluginConflictError, match="x.foo"):
        mp.install(PluginDescriptor(plugin_id="b", capabilities=[_tool_cap("x", "foo")]))


def test_manager_skips_a_clashing_plugin_and_keeps_the_first(caplog):
    mp = SimpleMarketplace()
    first = PluginDescriptor(
        plugin_id="demo", description="first", capabilities=[_tool_cap("demo", "t")]
    )
    second = PluginDescriptor(
        plugin_id="demo", description="second", capabilities=[_tool_cap("demo", "t")]
    )

    with caplog.at_level("WARNING", logger="regnexe.marketplace"):
        mp.load(DefaultPluginManager().register_descriptor(first).register_descriptor(second))

    assert [p.description for p in mp.list_enabled()] == ["first"]
    assert "Skipping plugin 'demo'" in caplog.text


# ---------------------------------------------------------------- enable / disable / uninstall


def test_disable_hides_a_plugin_everywhere_and_enable_restores_it():
    mp = _market(WeatherPlugin())
    version = mp.version

    mp.disable("weather")

    assert mp.list_enabled() == [] and mp.search("") == []
    assert mp.find("weather.get_weather") is None
    with pytest.raises(KeyError):
        mp.resolve("weather.get_weather")
    assert mp.version > version

    mp.enable("weather")

    assert mp.find("weather.get_weather") is not None


def test_enable_and_disable_of_unknown_plugin_are_noops():
    mp = SimpleMarketplace()

    mp.enable("ghost")
    mp.disable("ghost")

    assert mp.list_enabled() == [] and mp.version == 0


def test_uninstall_frees_ids_for_reinstall():
    mp = SimpleMarketplace()
    plugin_desc = PluginDescriptor(plugin_id="bar", capabilities=[_tool_cap("bar", "foo")])
    mp.install(plugin_desc)

    mp.uninstall("bar")
    mp.install(plugin_desc)

    assert mp.find("bar.foo") is not None


# ---------------------------------------------------------------- descriptors


def test_capability_fills_name_and_description_from_its_backing_object():
    cap = _tool_cap("p", "greet")
    assert (cap.name, cap.description) == ("greet", "greet tool")

    skill = CapabilityDescriptor(
        "s", "s", CapabilityType.SKILL, skill=SkillSpec(name="sk", description="d")
    )
    assert (skill.name, skill.description) == ("sk", "d")

    sub = CapabilityDescriptor(
        "a", "a", CapabilityType.SUB_AGENT, sub_agent={"name": "ag", "description": "x"}
    )
    assert (sub.name, sub.description) == ("ag", "x")


def test_skill_capability_rejects_a_tool():
    tool = StructuredTool.from_function(func=lambda: "ok", name="t", description="d")

    with pytest.raises(ValueError, match="never own tools"):
        CapabilityDescriptor("s", "s", CapabilityType.SKILL, tool=tool)


def test_plugin_descriptor_builder_wraps_raw_objects():
    tool = StructuredTool.from_function(func=lambda: "ok", name="t", description="d")

    built = (
        PluginDescriptor.builder()
        .plugin_id("p")
        .name("P")
        .version("3")
        .tool(tool)
        .skill_config(SkillSpec(name="sk", description="d", instructions="i"))
        .sub_agent_config({"name": "ag", "description": "x", "system_prompt": "p"})
        .build()
    )

    assert [c.capability_id for c in built.capabilities] == ["p.t", "p.sk", "p.ag"]
    assert [c.type for c in built.capabilities] == [
        CapabilityType.MCP_TOOL,
        CapabilityType.SKILL,
        CapabilityType.SUB_AGENT,
    ]


def test_plugin_descriptor_builder_needs_a_plugin_id_for_capabilities():
    with pytest.raises(ValueError, match="plugin_id must be set"):
        PluginDescriptor.builder().skill_config(SkillSpec(name="sk")).build()


# ---------------------------------------------------------------- builder / agent


def test_builder_requires_a_model():
    with pytest.raises(ValueError, match="No model configured"):
        RegnexeAgentBuilder().build()


def test_duplicate_code_defined_registration_fails_loudly():
    builder = (
        RegnexeAgentBuilder()
        .with_model(ScriptedChatModel(responses=[]))
        .with_skill("dup", "first", "one")
    )

    with pytest.raises(PluginConflictError, match="dup"):
        builder.with_skill("dup", "second", "two")


def test_builder_registration_order_decides_which_decorated_duplicate_wins():
    @agent_skill(id="same", description="first", system_prompt="one")
    class First:
        pass

    @agent_skill(id="same", description="second", system_prompt="two")
    class Second:
        pass

    agent = (
        RegnexeAgentBuilder()
        .with_model(ScriptedChatModel(responses=[]))
        .with_plugin(First(), Second())
        .build()
    )

    assert agent.marketplace.resolve("same").skill.description == "first"


def test_with_tool_uses_the_tool_name_as_capability_id():
    tool = StructuredTool.from_function(func=lambda: "ok", name="ping", description="Ping")

    agent = (
        RegnexeAgentBuilder().with_model(ScriptedChatModel(responses=[])).with_tool(tool).build()
    )

    assert agent.marketplace.resolve("ping").tool is tool


async def test_agent_rebuilds_its_graph_when_the_marketplace_changes(recorder):
    agent = (
        RegnexeAgentBuilder()
        .with_model(ScriptedChatModel(responses=[ai("a"), ai("b")]))
        .with_plugin(WeatherPlugin())
        .with_event_listener(recorder)
        .build()
    )
    first_graph = agent._deep_agent

    await agent.ainvoke("hi", session_id="s1")
    assert agent._deep_agent is first_graph  # unchanged marketplace -> reused

    agent.marketplace.disable("weather")
    await agent.ainvoke("hi again", session_id="s2")

    assert agent._deep_agent is not first_graph


async def test_disabled_plugin_tools_are_not_offered_to_the_model():
    model = ScriptedChatModel(responses=[ai("a"), ai("b")])
    agent = RegnexeAgentBuilder().with_model(model).with_plugin(WeatherPlugin()).build()

    await agent.ainvoke("hi", session_id="s1")
    assert "get_weather" in model.bound_tool_names

    agent.marketplace.disable("weather")
    await agent.ainvoke("hi again", session_id="s2")

    assert "get_weather" not in model.bound_tool_names


# ---------------------------------------------------------------- sub-agents share tools by name


async def test_subagent_tools_can_name_marketplace_tools(recorder):
    main = ScriptedChatModel(
        responses=[
            ai(
                "",
                tool_call("task", {"description": "weather in X", "subagent_type": "helper"}, "t1"),
            ),
            ai("All done."),
        ]
    )
    sub = ScriptedChatModel(
        responses=[
            ai("", tool_call("get_weather", {"city": "X"}, "s1")),
            ai("sunny"),
        ]
    )
    agent = (
        RegnexeAgentBuilder()
        .with_model(main)
        .with_plugin(WeatherPlugin())
        .with_subagent(
            "helper",
            {
                "name": "helper",
                "description": "Helps",
                "system_prompt": "Help.",
                "tools": ["get_weather"],
                "model": sub,
            },
        )
        .with_event_listener(recorder)
        .build()
    )

    result = await agent.ainvoke("go")

    assert result.status == "completed"
    inner = [e for e in recorder.of("TOOL_RESULT") if e[1] == "get_weather"]
    assert inner and inner[0][2]["output"] == "sunny"
    assert inner[0][2]["nested_under"] == {"type": "subagent", "name": "helper"}


def test_subagent_with_unknown_tool_name_fails_at_build_time():
    builder = (
        RegnexeAgentBuilder()
        .with_model(ScriptedChatModel(responses=[]))
        .with_subagent(
            "helper",
            {"name": "helper", "description": "d", "system_prompt": "p", "tools": ["missing"]},
        )
    )

    with pytest.raises(ValueError, match="not found in the marketplace"):
        builder.build()
