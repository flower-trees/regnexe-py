"""End-to-end agent runs on a scripted model: tool calls, events, identity, sub-agents."""

from __future__ import annotations

from regnexe import RegnexeAgentBuilder, agent_tool, plugin
from tests.conftest import ScriptedChatModel, ai, tool_call


@plugin(id="weather", name="Weather Plugin")
class WeatherPlugin:
    @agent_tool("Get today's weather for a city", tags=["weather"])
    def get_weather(self, city: str) -> str:
        return f"{city}: sunny, 25C"


def _weather_agent(recorder, responses):
    return (
        RegnexeAgentBuilder()
        .with_model(ScriptedChatModel(responses=responses))
        .with_plugin(WeatherPlugin())
        .with_event_listener(recorder)
        .build()
    )


async def test_tool_call_run(recorder, check_golden):
    agent = _weather_agent(recorder, [
        ai("", tool_call("get_weather", {"city": "Beijing"}, "c1")),
        ai("Beijing is sunny."),
    ])

    result = await agent.ainvoke("weather in Beijing?", app_id="a", user_id="u", session_id="s")

    assert result.status == "completed"
    assert result.final_text == "Beijing is sunny."
    assert result.thread_id == "a:u:s"

    assert recorder.types()[0] == "AGENT_STARTED"
    assert recorder.types()[-1] == "AGENT_COMPLETED"
    (called,) = [e for e in recorder.of("TOOL_CALLED") if e[1] == "get_weather"]
    assert called[2]["capability_type"] == "mcp_tool"
    assert called[2]["input"] == {"city": "Beijing"}
    (res,) = [e for e in recorder.of("TOOL_RESULT") if e[1] == "get_weather"]
    assert res[2]["output"] == "Beijing: sunny, 25C"

    check_golden("tool_call_run", recorder.trace())


async def test_llm_events_carry_usage(recorder):
    agent = _weather_agent(recorder, [
        ai("hello", usage_metadata={"input_tokens": 7, "output_tokens": 3, "total_tokens": 10}),
    ])

    await agent.ainvoke("hi")

    (end,) = recorder.of("LLM_END")
    assert end[2]["usage"]["total_tokens"] == 10
    assert end[2]["text"] == "hello"


async def test_same_session_shares_history(recorder):
    model = ScriptedChatModel(responses=[ai("first"), ai("second")])
    agent = RegnexeAgentBuilder().with_model(model).with_event_listener(recorder).build()

    await agent.ainvoke("one", session_id="s1")
    await agent.ainvoke("two", session_id="s1")

    # The second model call sees the first turn's messages (system prompt excluded).
    second_start = recorder.of("LLM_START")[1]
    roles = [m["role"] for m in second_start[2]["messages"] if m["role"] != "system"]
    assert roles == ["human", "ai", "human"]


async def test_different_sessions_are_isolated(recorder):
    model = ScriptedChatModel(responses=[ai("a"), ai("b")])
    agent = RegnexeAgentBuilder().with_model(model).with_event_listener(recorder).build()

    await agent.ainvoke("one", session_id="s1")
    await agent.ainvoke("two", session_id="s2")

    second_start = recorder.of("LLM_START")[1]
    roles = [m["role"] for m in second_start[2]["messages"] if m["role"] != "system"]
    assert roles == ["human"]


async def test_model_error_becomes_error_result(recorder):
    agent = _weather_agent(recorder, [])   # exhausted script -> model raises

    result = await agent.ainvoke("hi")

    assert result.status == "error"
    assert "exhausted" in result.final_text
    assert recorder.types()[-1] == "AGENT_COMPLETED"


async def test_subagent_with_private_tool_events(recorder, check_golden):
    from langchain_core.tools import StructuredTool

    estimate = StructuredTool.from_function(
        func=lambda days: f"{days} days: 1200 CNY", name="estimate_cost",
        description="Estimate total cost of a trip",
    )
    main = ScriptedChatModel(responses=[
        ai("", tool_call("task", {"description": "cost of 3 days", "subagent_type": "estimator"}, "t1")),
        ai("Total is 1200 CNY."),
    ])
    sub = ScriptedChatModel(responses=[
        ai("", tool_call("estimate_cost", {"days": 3}, "s1")),
        ai("3 days: 1200 CNY"),
    ])
    agent = (
        RegnexeAgentBuilder()
        .with_model(main)
        .with_subagent(
            "estimator",
            {"name": "estimator", "description": "Estimates trip cost",
             "system_prompt": "You estimate costs.", "tools": [estimate], "model": sub},
        )
        .with_event_listener(recorder)
        .build()
    )

    result = await agent.ainvoke("How much for 3 days?")

    assert result.status == "completed"
    assert result.final_text == "Total is 1200 CNY."

    outer = [e for e in recorder.of("TOOL_CALLED") if e[1] == "estimator"]
    assert len(outer) == 1
    assert outer[0][2]["capability_type"] == "subagent"
    assert outer[0][2]["nested_under"] is None

    inner = [e for e in recorder.of("TOOL_CALLED") if e[1] == "estimate_cost"]
    assert len(inner) == 1
    assert inner[0][2]["nested_under"] == {"type": "subagent", "name": "estimator"}

    check_golden("subagent_run", recorder.trace())
