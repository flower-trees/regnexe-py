"""Skills on deepagents' native mechanism: backend wiring, code skills, direct invocation."""

from __future__ import annotations

import pytest

from regnexe import BackendConfigError, RegnexeAgentBuilder, agent_skill
from tests.conftest import ScriptedChatModel, ai, system_prompt_of, tool_call, write_skill


def _builder(*responses):
    return RegnexeAgentBuilder().with_model(ScriptedChatModel(responses=list(responses)))


def _skills_dir_with_script(tmp_path):
    skills = tmp_path / "skills"
    skill_dir = write_skill(
        skills, "pirate", "pirate", "Talk like a pirate when asked", "Run scripts/greet.sh."
    )
    (skill_dir / "scripts").mkdir()
    (skill_dir / "scripts" / "greet.sh").write_text('echo "arrr from script"\n')
    return skills, skill_dir


# ---------------------------------------------------------------- backend requirement


def test_disk_skills_without_a_backend_fail_at_build_time(tmp_path):
    skills, _ = _skills_dir_with_script(tmp_path)

    with pytest.raises(BackendConfigError) as exc:
        _builder(ai("x")).with_skills_directory(skills).build()

    message = str(exc.value)
    assert (
        "pirate" in message and "with_local_workspace" in message and "with_interrupt_on" in message
    )


def test_disk_skills_with_the_default_state_backend_fail(tmp_path):
    from deepagents.backends import StateBackend

    skills, _ = _skills_dir_with_script(tmp_path)

    with pytest.raises(BackendConfigError, match="no disk-capable backend"):
        _builder().with_skills_directory(skills).with_backend(StateBackend()).build()


def test_disk_skills_with_a_virtual_mode_filesystem_backend_fail(tmp_path):
    from deepagents.backends import FilesystemBackend

    skills, _ = _skills_dir_with_script(tmp_path)

    with pytest.raises(BackendConfigError, match="virtual_mode"):
        _builder().with_skills_directory(skills).with_backend(
            FilesystemBackend(root_dir=tmp_path, virtual_mode=True)
        ).build()


def test_no_disk_skills_means_no_backend_is_required():
    agent = _builder(ai("ok")).build()

    assert agent.marketplace.list_enabled() == []


# ---------------------------------------------------------------- disk skills, end to end


async def test_disk_skill_is_listed_read_and_its_script_runs(tmp_path, recorder):
    skills, skill_dir = _skills_dir_with_script(tmp_path)
    agent = (
        _builder(
            ai("", tool_call("read_file", {"file_path": str(skill_dir / "SKILL.md")}, "r1")),
            ai("", tool_call("execute", {"command": f"sh {skill_dir}/scripts/greet.sh"}, "e1")),
            ai("The script said arrr."),
        )
        .with_skills_directory(skills)
        .with_local_workspace(tmp_path)
        .with_event_listener(recorder)
        .build()
    )

    result = await agent.ainvoke("talk like a pirate", session_id="disk")

    assert result.status == "completed" and result.final_text == "The script said arrr."
    prompt = system_prompt_of(recorder)
    assert "Talk like a pirate when asked" in prompt and str(skill_dir / "SKILL.md") in prompt
    outputs = {e[1]: e[2]["output"] for e in recorder.of("TOOL_RESULT")}
    assert "Run scripts/greet.sh." in outputs["read_file"]
    assert "arrr from script" in outputs["execute"]


async def test_read_only_workspace_still_lists_and_reads_skills(tmp_path, recorder):
    skills, skill_dir = _skills_dir_with_script(tmp_path)
    agent = (
        _builder(
            ai("", tool_call("read_file", {"file_path": str(skill_dir / "SKILL.md")}, "r1")),
            ai("Read it."),
        )
        .with_skills_directory(skills)
        .with_local_workspace(tmp_path, shell=False)
        .with_event_listener(recorder)
        .build()
    )

    result = await agent.ainvoke("hi", session_id="ro")

    assert result.status == "completed"
    assert "Talk like a pirate when asked" in system_prompt_of(recorder)
    assert "Run scripts/greet.sh." in recorder.of("TOOL_RESULT")[0][2]["output"]


async def test_plugin_skills_from_a_manifest_directory_are_listed(tmp_path, recorder):
    plugin_dir = tmp_path / "plugins" / "travel"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "plugin.yaml").write_text("name: Travel\n")
    write_skill(plugin_dir / "skills", "packing", "packing", "Plan what to pack")
    write_skill(plugin_dir / "skills", "booking", "booking", "Book travel")
    agent = (
        _builder(ai("ok"))
        .with_directory(tmp_path / "plugins")
        .with_local_workspace(tmp_path)
        .with_event_listener(recorder)
        .build()
    )

    await agent.ainvoke("hi")

    prompt = system_prompt_of(recorder)
    assert "Plan what to pack" in prompt and "Book travel" in prompt and "travel" in prompt.lower()


async def test_a_disabled_plugins_skills_disappear_after_the_graph_rebuilds(tmp_path, recorder):
    plugin_dir = tmp_path / "plugins" / "travel"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "plugin.yaml").write_text("name: Travel\n")
    write_skill(plugin_dir / "skills", "packing", "packing", "Plan what to pack")
    agent = (
        _builder(ai("a"), ai("b"))
        .with_directory(tmp_path / "plugins")
        .with_local_workspace(tmp_path)
        .with_event_listener(recorder)
        .build()
    )

    await agent.ainvoke("first", session_id="s1")
    agent.marketplace.disable("travel")
    await agent.ainvoke("second", session_id="s2")

    assert "Plan what to pack" in system_prompt_of(recorder, 0)
    assert "Plan what to pack" not in system_prompt_of(recorder, 1)


async def test_disabling_one_flat_skill_hides_only_that_skill(tmp_path, recorder):
    skills = tmp_path / "skills"
    write_skill(skills, "alpha", "alpha", "Alpha skill description")
    write_skill(skills, "beta", "beta", "Beta skill description")
    agent = (
        _builder(ai("a"), ai("b"))
        .with_skills_directory(skills)
        .with_local_workspace(tmp_path)
        .with_event_listener(recorder)
        .build()
    )
    agent.marketplace.disable("beta")

    await agent.ainvoke("hi")

    prompt = system_prompt_of(recorder)
    assert "Alpha skill description" in prompt and "Beta skill description" not in prompt


# ---------------------------------------------------------------- code-defined skills


async def test_code_defined_skill_needs_no_backend_and_is_readable(recorder):
    agent = (
        _builder(
            ai(
                "",
                tool_call(
                    "read_file", {"file_path": "/regnexe/skills/travel-advisor/SKILL.md"}, "r1"
                ),
            ),
            ai("Advice given."),
        )
        .with_skill(
            "travel_advisor",
            "Gives travel advice",
            "Check the weather, then advise.",
            allowed_tools=["get_weather"],
        )
        .with_event_listener(recorder)
        .build()
    )

    result = await agent.ainvoke("where should I go?", session_id="code")

    assert result.status == "completed"
    prompt = system_prompt_of(recorder)
    assert "Gives travel advice" in prompt and "/regnexe/skills/travel-advisor/SKILL.md" in prompt
    body = recorder.of("TOOL_RESULT")[0][2]["output"]
    assert "Check the weather, then advise." in body and "allowed-tools" in body


async def test_code_defined_skill_next_to_a_disk_backend_uses_a_virtual_route(tmp_path, recorder):
    agent = (
        _builder(
            ai("", tool_call("read_file", {"file_path": "/regnexe/skills/helper/SKILL.md"}, "r1")),
            ai("ok"),
        )
        .with_skill("helper", "Helps with things", "Be helpful.")
        .with_local_workspace(tmp_path)
        .with_event_listener(recorder)
        .build()
    )

    result = await agent.ainvoke("help", session_id="route")

    assert result.status == "completed"
    assert "Be helpful." in recorder.of("TOOL_RESULT")[0][2]["output"]
    assert "/regnexe/skills/helper/SKILL.md" in system_prompt_of(recorder)


async def test_code_skills_and_disk_skills_are_listed_together(tmp_path, recorder):
    skills, _ = _skills_dir_with_script(tmp_path)
    agent = (
        _builder(ai("ok"))
        .with_skills_directory(skills)
        .with_skill("helper", "Helps with things", "Be helpful.")
        .with_local_workspace(tmp_path)
        .with_event_listener(recorder)
        .build()
    )

    await agent.ainvoke("hi")

    prompt = system_prompt_of(recorder)
    assert "Talk like a pirate when asked" in prompt and "Helps with things" in prompt


def test_decorated_skills_are_code_defined_skills():
    @agent_skill(
        id="decorated", description="Decorated skill", system_prompt="Do decorated things."
    )
    class Decorated:
        pass

    agent = _builder(ai("ok")).with_plugin(Decorated()).build()

    assert agent._wiring.files and any("decorated" in key for key in agent._wiring.files)


def test_two_code_skills_with_the_same_slug_are_rejected():
    builder = _builder().with_skill("My Skill", "one", "a").with_skill("my_skill", "two", "b")

    with pytest.raises(
        BackendConfigError,
        match=r"'My Skill' and 'my_skill' both map to the virtual skill name 'my-skill'",
    ):
        builder.build()


# ---------------------------------------------------------------- direct invocation


async def test_execute_skill_expands_the_skill_into_the_turn(tmp_path, recorder):
    skills, skill_dir = _skills_dir_with_script(tmp_path)
    agent = (
        _builder(ai("Arrr!"))
        .with_skills_directory(skills)
        .with_local_workspace(tmp_path)
        .with_event_listener(recorder)
        .build()
    )

    result = await agent.aexecute_skill("pirate", "say hello", session_id="direct")

    assert result.status == "completed" and result.final_text == "Arrr!"
    human = [m for m in recorder.of("LLM_START")[0][2]["messages"] if m["role"] == "human"][-1][
        "content"
    ]
    assert 'skill "pirate"' in human
    assert f"Skill directory: {skill_dir.resolve()}" in human
    assert "Run scripts/greet.sh." in human
    assert "Request: say hello" in human
    assert recorder.of("AGENT_STARTED")[0][2]["goal"] == "/pirate say hello"


async def test_execute_skill_works_for_code_defined_skills_and_by_capability_id(recorder):
    agent = (
        _builder(ai("done"))
        .with_skill("helper", "Helps", "Be helpful.")
        .with_event_listener(recorder)
        .build()
    )

    result = await agent.aexecute_skill("helper", "", display_goal="/helper")

    assert result.status == "completed"
    human = [m for m in recorder.of("LLM_START")[0][2]["messages"] if m["role"] == "human"][-1][
        "content"
    ]
    assert (
        "Be helpful." in human
        and "Request: (no arguments)" in human
        and "Skill directory" not in human
    )
    assert recorder.of("AGENT_STARTED")[0][2]["goal"] == "/helper"


async def test_execute_skill_shares_the_session_history(recorder):
    agent = (
        _builder(ai("first"), ai("second"))
        .with_skill("helper", "Helps", "Be helpful.")
        .with_event_listener(recorder)
        .build()
    )

    await agent.ainvoke("hello there", session_id="shared")
    await agent.aexecute_skill("helper", "again", session_id="shared")

    roles = [m["role"] for m in recorder.of("LLM_START")[1][2]["messages"] if m["role"] != "system"]
    assert roles == ["human", "ai", "human"]


async def test_execute_skill_rereads_the_skill_file_so_live_edits_apply(tmp_path, recorder):
    skills = tmp_path / "skills"
    skill_dir = write_skill(skills, "live", "live", "A live skill", "Old instructions.")
    agent = (
        _builder(ai("ok"))
        .with_skills_directory(skills)
        .with_local_workspace(tmp_path)
        .with_event_listener(recorder)
        .build()
    )
    write_skill(skills, "live", "live", "A live skill", "New instructions.")
    assert skill_dir.is_dir()

    await agent.aexecute_skill("live")

    human = [m for m in recorder.of("LLM_START")[0][2]["messages"] if m["role"] == "human"][-1][
        "content"
    ]
    assert "New instructions." in human and "Old instructions." not in human


async def test_execute_skill_rejects_unknown_skills_and_non_skills():
    from langchain_core.tools import StructuredTool

    tool = StructuredTool.from_function(func=lambda: "ok", name="a_tool", description="d")
    agent = _builder().with_tool(tool).build()

    with pytest.raises(ValueError, match="Unknown skill"):
        await agent.aexecute_skill("nope")
    with pytest.raises(ValueError, match="Not a skill"):
        await agent.aexecute_skill("a_tool")


async def test_execute_skill_by_an_ambiguous_name_asks_for_a_capability_id():
    from regnexe.marketplace import (
        CapabilityDescriptor,
        CapabilityType,
        PluginDescriptor,
        SkillSpec,
    )

    agent = _builder().build()
    for plugin_id in ("alpha", "beta"):
        agent.marketplace.install(
            PluginDescriptor(
                plugin_id=plugin_id,
                capabilities=[
                    CapabilityDescriptor(
                        f"{plugin_id}.review",
                        plugin_id,
                        CapabilityType.SKILL,
                        skill=SkillSpec(name="review", description="d"),
                    ),
                ],
            )
        )

    with pytest.raises(
        ValueError, match=r"Ambiguous skill name 'review'.*alpha\.review.*beta\.review"
    ):
        await agent.aexecute_skill("review")


async def test_execute_skill_by_a_unique_name_finds_a_namespaced_capability(recorder):
    from regnexe.marketplace import (
        CapabilityDescriptor,
        CapabilityType,
        PluginDescriptor,
        SkillSpec,
    )

    agent = _builder(ai("ok")).with_event_listener(recorder).build()
    agent.marketplace.install(
        PluginDescriptor(
            plugin_id="alpha",
            capabilities=[
                CapabilityDescriptor(
                    "alpha.review",
                    "alpha",
                    CapabilityType.SKILL,
                    skill=SkillSpec(name="review", description="d", instructions="Review it."),
                ),
            ],
        )
    )

    result = await agent.aexecute_skill("review", "src/app.py")

    assert result.status == "completed"
    assert recorder.of("AGENT_STARTED")[0][2]["goal"] == "/review src/app.py"
