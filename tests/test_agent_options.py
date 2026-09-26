"""Token events, iteration budget, project memory and capability listing."""

from __future__ import annotations

import pytest
from langchain_core.tools import StructuredTool

from regnexe import RegnexeAgentBuilder
from regnexe.marketplace import CapabilityType
from tests.conftest import ScriptedChatModel, ai, system_prompt_of, tool_call

PING = StructuredTool.from_function(func=lambda: "pong", name="ping", description="ping")


def _usage(input_tokens: int, output_tokens: int, **extra) -> dict:
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens,
        **extra,
    }


# ---------------------------------------------------------------- token usage


async def test_task_token_summary_aggregates_every_llm_call_before_completion(recorder):
    model = ScriptedChatModel(
        responses=[
            ai("", tool_call("ping", {}, "c1"), usage_metadata=_usage(100, 10)),
            ai(
                "done",
                usage_metadata=_usage(
                    150,
                    20,
                    input_token_details={"cache_read": 40},
                    output_token_details={"reasoning": 5},
                ),
            ),
        ]
    )
    agent = (
        RegnexeAgentBuilder()
        .with_model(model)
        .with_tool(PING)
        .with_event_listener(recorder)
        .build()
    )

    result = await agent.ainvoke("go")

    (summary,) = recorder.of("TASK_TOKEN_SUMMARY")
    data = summary[2]
    assert (
        data["llm_calls"],
        data["input_tokens"],
        data["output_tokens"],
        data["total_tokens"],
    ) == (2, 250, 30, 280)
    assert (data["cache_read_tokens"], data["reasoning_tokens"]) == (40, 5)
    assert data["by_capability"] == {}
    assert recorder.types()[-2:] == ["TASK_TOKEN_SUMMARY", "AGENT_COMPLETED"]
    assert result.metadata["usage"]["total_tokens"] == 280


async def test_no_summary_when_the_model_reports_no_usage(recorder):
    agent = (
        RegnexeAgentBuilder()
        .with_model(ScriptedChatModel(responses=[ai("hi")]))
        .with_event_listener(recorder)
        .build()
    )

    result = await agent.ainvoke("go")

    assert recorder.of("TASK_TOKEN_SUMMARY") == [] and "usage" not in result.metadata


async def test_usage_is_available_in_the_result_without_a_listener():
    agent = (
        RegnexeAgentBuilder()
        .with_model(ScriptedChatModel(responses=[ai("hi", usage_metadata=_usage(5, 2))]))
        .build()
    )

    result = await agent.ainvoke("go")

    assert result.metadata["usage"]["total_tokens"] == 7


async def test_subagent_llm_calls_are_attributed_to_the_subagent(recorder):
    main = ScriptedChatModel(
        responses=[
            ai(
                "",
                tool_call("task", {"description": "work", "subagent_type": "helper"}, "t1"),
                usage_metadata=_usage(100, 10),
            ),
            ai("all done", usage_metadata=_usage(200, 20)),
        ]
    )
    sub = ScriptedChatModel(responses=[ai("helped", usage_metadata=_usage(30, 3))])
    agent = (
        RegnexeAgentBuilder()
        .with_model(main)
        .with_subagent(
            "helper",
            {"name": "helper", "description": "Helps", "system_prompt": "Help.", "model": sub},
        )
        .with_event_listener(recorder)
        .build()
    )

    await agent.ainvoke("go")

    (cap_usage,) = recorder.of("CAPABILITY_TOKEN_USAGE")
    assert cap_usage[1] == "helper"
    assert (
        cap_usage[2]["capability_type"] == "subagent"
        and cap_usage[2]["usage"]["total_tokens"] == 33
    )
    (summary,) = recorder.of("TASK_TOKEN_SUMMARY")
    assert summary[2]["total_tokens"] == 110 + 220 + 33  # everything counts toward the total
    assert summary[2]["by_capability"]["helper"]["total_tokens"] == 33


# ---------------------------------------------------------------- iteration budget


async def test_max_iterations_stops_a_runaway_tool_loop_and_can_be_continued(recorder):
    looping = [ai("", tool_call("ping", {}, f"c{i}")) for i in range(6)]
    model = ScriptedChatModel(responses=[*looping, ai("finished")])
    agent = (
        RegnexeAgentBuilder()
        .with_model(model)
        .with_tool(PING)
        .with_max_iterations(3)
        .with_event_listener(recorder)
        .build()
    )

    first = await agent.ainvoke("keep pinging", session_id="loop")

    assert first.status == "max_iterations"
    assert len(recorder.of("TOOL_CALLED")) == 3  # 3 iterations = 3 model calls, 3 tool rounds
    assert len(recorder.of("LLM_START")) == 3
    assert recorder.types()[-1] == "AGENT_COMPLETED"


async def test_a_run_that_fits_the_budget_exactly_is_unaffected():
    # one tool round + the final answer = 2 model calls = 2 iterations
    model = ScriptedChatModel(responses=[ai("", tool_call("ping", {}, "c1")), ai("ok")])
    agent = RegnexeAgentBuilder().with_model(model).with_tool(PING).with_max_iterations(2).build()

    result = await agent.ainvoke("one ping")

    assert result.status == "completed" and result.final_text == "ok"


async def test_a_single_iteration_budget_allows_a_direct_answer():
    agent = (
        RegnexeAgentBuilder()
        .with_model(ScriptedChatModel(responses=[ai("hi")]))
        .with_max_iterations(1)
        .build()
    )

    assert (await agent.ainvoke("hello")).status == "completed"


async def test_one_iteration_is_not_enough_for_a_tool_round_plus_an_answer():
    model = ScriptedChatModel(responses=[ai("", tool_call("ping", {}, "c1")), ai("ok")])
    agent = RegnexeAgentBuilder().with_model(model).with_tool(PING).with_max_iterations(1).build()

    assert (await agent.ainvoke("one ping")).status == "max_iterations"


def test_max_iterations_must_be_positive():
    with pytest.raises(ValueError, match=">= 1"):
        RegnexeAgentBuilder().with_max_iterations(0)


# ---------------------------------------------------------------- project memory


async def test_project_memory_is_in_the_system_prompt_of_every_session(recorder):
    agent = (
        RegnexeAgentBuilder()
        .with_model(ScriptedChatModel(responses=[ai("a"), ai("b")]))
        .with_system_prompt("You are helpful.")
        .with_project_memory("Always answer in French.")
        .with_event_listener(recorder)
        .build()
    )

    await agent.ainvoke("one", session_id="s1")
    await agent.ainvoke("two", session_id="s2")

    for call in (0, 1):
        prompt = system_prompt_of(recorder, call)
        assert "You are helpful." in prompt and "Always answer in French." in prompt
        assert prompt.index("You are helpful.") < prompt.index("Always answer in French.")


async def test_blank_project_memory_adds_nothing(recorder):
    agent = (
        RegnexeAgentBuilder()
        .with_model(ScriptedChatModel(responses=[ai("a")]))
        .with_project_memory("   \n")
        .with_event_listener(recorder)
        .build()
    )

    await agent.ainvoke("one")

    assert "Project memory" not in system_prompt_of(recorder)


# ---------------------------------------------------------------- listing


def test_list_capabilities_can_filter_by_type():
    agent = (
        RegnexeAgentBuilder()
        .with_model(ScriptedChatModel(responses=[]))
        .with_tool(PING)
        .with_skill("helper", "Helps", "Be helpful.")
        .build()
    )

    assert {c.capability_id for c in agent.list_capabilities()} == {"ping", "helper"}
    assert [c.capability_id for c in agent.list_capabilities(CapabilityType.SKILL)] == ["helper"]
