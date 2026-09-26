"""Human-in-the-loop interrupt/resume and user-triggered cancellation."""

from __future__ import annotations

import asyncio

from langchain_core.tools import StructuredTool

from regnexe import RegnexeAgentBuilder, agent_tool, plugin
from tests.conftest import ScriptedChatModel, ai, tool_call


@plugin(id="mail", name="Mail Plugin")
class MailPlugin:
    def __init__(self) -> None:
        self.sent: list[str] = []

    @agent_tool("Send an email")
    def send_email(self, to: str) -> str:
        self.sent.append(to)
        return f"sent to {to}"


async def test_interrupt_then_approve(recorder):
    mail = MailPlugin()
    model = ScriptedChatModel(
        responses=[
            ai("", tool_call("send_email", {"to": "bob@example.com"}, "c1")),
            ai("Email sent."),
        ]
    )
    agent = (
        RegnexeAgentBuilder()
        .with_model(model)
        .with_plugin(mail)
        .with_interrupt_on({"send_email": True})
        .with_event_listener(recorder)
        .build()
    )

    paused = await agent.ainvoke("mail bob", session_id="hitl")

    assert paused.status == "interrupted"
    assert paused.metadata["interrupt"], "pending approval payload expected"
    assert mail.sent == []  # gated: the tool has not run yet

    done = await agent.aresume([{"type": "approve"}], session_id="hitl")

    assert done.status == "completed"
    assert done.final_text == "Email sent."
    assert mail.sent == ["bob@example.com"]


async def test_interrupt_then_reject(recorder):
    mail = MailPlugin()
    model = ScriptedChatModel(
        responses=[
            ai("", tool_call("send_email", {"to": "bob@example.com"}, "c1")),
            ai("Understood, not sending."),
        ]
    )
    agent = (
        RegnexeAgentBuilder()
        .with_model(model)
        .with_plugin(mail)
        .with_interrupt_on({"send_email": True})
        .build()
    )

    paused = await agent.ainvoke("mail bob", session_id="hitl-reject")
    assert paused.status == "interrupted"

    done = await agent.aresume([{"type": "reject", "message": "not now"}], session_id="hitl-reject")

    assert done.status == "completed"
    assert mail.sent == []


async def test_cancel_in_flight_then_continue(recorder):
    tool_started = asyncio.Event()

    async def slow(topic: str) -> str:
        tool_started.set()
        await asyncio.sleep(30)
        return f"report on {topic}"

    slow_tool = StructuredTool.from_function(
        coroutine=slow, name="slow_report", description="Slow report generator"
    )
    model = ScriptedChatModel(
        responses=[
            ai("", tool_call("slow_report", {"topic": "Q2"}, "c1")),
            ai("Fresh answer after cancel."),
        ]
    )
    agent = (
        RegnexeAgentBuilder()
        .with_model(model)
        .with_tool(slow_tool)
        .with_event_listener(recorder)
        .build()
    )

    run = asyncio.create_task(agent.ainvoke("report Q2", session_id="cx"))
    await asyncio.wait_for(tool_started.wait(), timeout=10)

    assert await agent.acancel(session_id="cx") is True
    result = await asyncio.wait_for(run, timeout=10)

    assert result.status == "cancelled"
    assert recorder.types()[-1] == "AGENT_COMPLETED"
    assert await agent.acancel(session_id="cx") is False  # nothing in flight any more


async def test_cancel_without_running_task_returns_false():
    agent = RegnexeAgentBuilder().with_model(ScriptedChatModel(responses=[])).build()

    assert await agent.acancel(session_id="none") is False
