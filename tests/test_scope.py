"""enabled.yml read/write, scope merging and builder wiring."""

from __future__ import annotations

from regnexe import RegnexeAgentBuilder, Scope, agent_skill
from regnexe.marketplace.scope import (
    EnabledStateLoader,
    EnabledStateWriter,
    ScopedEnabledState,
    ScopeResolver,
)
from tests.conftest import ScriptedChatModel


def test_missing_or_empty_file_loads_as_empty(tmp_path):
    loader = EnabledStateLoader()

    assert loader.load(tmp_path / "nope.yml") == {}
    (tmp_path / "empty.yml").write_text("")
    assert loader.load(tmp_path / "empty.yml") == {}


def test_loader_parses_global_id_booleans(tmp_path):
    path = tmp_path / "enabled.yml"
    path.write_text(
        "weather-tools@personal: false\nsecurity-review@default: true\nquoted@m: 'true'\n"
    )

    assert EnabledStateLoader().load(path) == {
        "weather-tools@personal": False,
        "security-review@default": True,
        "quoted@m": True,
    }


def test_unparseable_file_loads_as_empty_with_a_warning(tmp_path, caplog):
    path = tmp_path / "enabled.yml"
    path.write_text("a: [unclosed")

    with caplog.at_level("WARNING", logger="regnexe.marketplace"):
        assert EnabledStateLoader().load(path) == {}
    assert "Failed to parse enabled.yml" in caplog.text


def test_writer_creates_the_file_and_parent_directories(tmp_path):
    path = tmp_path / "nested" / "dir" / "enabled.yml"

    EnabledStateWriter().set_enabled(path, "a@m", False)

    assert EnabledStateLoader().load(path) == {"a@m": False}


def test_writer_preserves_other_keys_and_overwrites_values(tmp_path):
    path = tmp_path / "enabled.yml"
    writer = EnabledStateWriter()
    writer.set_enabled(path, "a@m", True)
    writer.set_enabled(path, "b@m", False)

    writer.set_enabled(path, "a@m", False)

    assert EnabledStateLoader().load(path) == {"a@m": False, "b@m": False}


def test_writer_remove_drops_only_that_key(tmp_path):
    path = tmp_path / "enabled.yml"
    writer = EnabledStateWriter()
    writer.set_enabled(path, "a@m", True)
    writer.set_enabled(path, "b@m", False)

    writer.remove(path, "a@m")

    assert EnabledStateLoader().load(path) == {"b@m": False}


def test_writer_remove_on_missing_file_or_key_is_a_noop(tmp_path):
    path = tmp_path / "enabled.yml"

    EnabledStateWriter().remove(path, "a@m")
    assert not path.exists()

    EnabledStateWriter().set_enabled(path, "x@m", True)
    EnabledStateWriter().remove(path, "a@m")
    assert EnabledStateLoader().load(path) == {"x@m": True}


def test_writer_leaves_no_temp_file_behind(tmp_path):
    path = tmp_path / "enabled.yml"

    EnabledStateWriter().set_enabled(path, "a@m", True)

    assert [p.name for p in tmp_path.iterdir()] == ["enabled.yml"]


def test_resolver_layers_later_wins_and_unrelated_keys_are_kept():
    resolver = ScopeResolver()
    layers = [
        ScopedEnabledState(Scope.USER, {"a@m": True, "b@m": False}),
        ScopedEnabledState(Scope.PROJECT, {"a@m": False, "c@m": True}),
    ]

    assert resolver.resolve(layers) == {"a@m": False, "b@m": False, "c@m": True}


def test_resolver_empty_and_none_layers():
    resolver = ScopeResolver()

    assert resolver.resolve([]) == {}
    assert resolver.resolve([ScopedEnabledState(Scope.USER, None)]) == {}  # type: ignore[arg-type]


def test_undeclared_plugins_default_to_enabled():
    resolver = ScopeResolver()

    assert resolver.is_enabled({}, "anything@m") is True
    assert resolver.is_enabled({"x@m": False}, "x@m") is False


def test_builder_applies_scoped_enabled_state_with_the_marketplace_suffix_stripped(tmp_path):
    @agent_skill(id="alpha", description="a", system_prompt="a")
    class Alpha:
        pass

    @agent_skill(id="beta", description="b", system_prompt="b")
    class Beta:
        pass

    user, project = tmp_path / "user.yml", tmp_path / "project.yml"
    user.write_text("alpha@market: false\nbeta@market: false\n")
    project.write_text("beta@market: true\n")  # project overrides user

    agent = (
        RegnexeAgentBuilder()
        .with_model(ScriptedChatModel(responses=[]))
        .with_plugin(Alpha(), Beta())
        .with_enabled_state(
            {Scope.USER: user, Scope.PROJECT: project, Scope.LOCAL: None},
            priority_order=[Scope.USER, Scope.PROJECT, Scope.LOCAL],
        )
        .build()
    )

    assert [p.plugin_id for p in agent.marketplace.list_enabled()] == ["beta"]
