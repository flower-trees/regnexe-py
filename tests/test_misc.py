"""Small pure-logic units: session key, listener filtering, model spec parsing."""

from __future__ import annotations

import pytest

from regnexe import AbstractEventListener, Vendor
from regnexe.llm.model_provider import ModelProvider
from regnexe.session.session_key import SessionKey


def test_session_key_roundtrip():
    key = SessionKey()

    thread_id = key.to_thread_id("app", "user", "sess")

    assert thread_id == "app:user:sess"
    assert key.from_thread_id(thread_id) == ("app", "user", "sess")


def test_session_key_keeps_colons_in_session_id():
    assert SessionKey().from_thread_id("a:u:s:1") == ("a", "u", "s:1")


def test_session_key_rejects_malformed_thread_id():
    with pytest.raises(ValueError, match="Invalid thread_id"):
        SessionKey().from_thread_id("only:two")


async def test_abstract_listener_hides_llm_events_by_default():
    seen: list[str] = []

    class L(AbstractEventListener):
        async def on_event(self, event_type, name, data):
            seen.append(event_type)

    listener = L()
    for event_type in ("LLM_START", "LLM_END", "TOOL_CALLED"):
        await listener.dispatch(event_type, "n", {})

    assert seen == ["TOOL_CALLED"]


async def test_abstract_listener_can_show_llm_events():
    seen: list[str] = []

    class L(AbstractEventListener):
        async def on_event(self, event_type, name, data):
            seen.append(event_type)

    listener = L(show_llm_events=True)
    await listener.dispatch("LLM_START", "n", {})

    assert seen == ["LLM_START"]


def test_model_spec_requires_vendor_and_name():
    with pytest.raises(ValueError, match="expected 'vendor:model_name'"):
        ModelProvider().resolve_from_spec("qwen-max")


def test_model_spec_resolves_openai_compatible_vendor(monkeypatch):
    monkeypatch.setenv("ALIYUN_KEY", "sk-test")

    model = ModelProvider().resolve(Vendor.ALIYUN, "qwen-max")

    assert model.model_name == "qwen-max"
    assert "dashscope.aliyuncs.com" in str(model.openai_api_base)
