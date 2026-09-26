"""Directory loaders: manifest plugins, flat skills, script tools, sub-agents."""

from __future__ import annotations

import json

from langchain_core.tools import BaseTool

from regnexe.marketplace import CapabilityType, SimpleMarketplace
from regnexe.marketplace.loader import DefaultPluginManager, ManifestPluginLoader, load_skill_spec
from tests.conftest import write_skill


def _load(*, directory=None, plugin_directory=None, skills_directory=None) -> SimpleMarketplace:
    manager = DefaultPluginManager()
    for d in directory if isinstance(directory, list) else [directory] if directory else []:
        manager.add_directory(d)
    if plugin_directory:
        manager.add_plugin_directory(plugin_directory)
    if skills_directory:
        manager.add_skills_directory(skills_directory)
    mp = SimpleMarketplace()
    mp.load(manager)
    return mp


def _plugin(mp: SimpleMarketplace, plugin_id: str):
    return next(p for p in mp.list_enabled() if p.plugin_id == plugin_id)


# ---------------------------------------------------------------- manifests


def test_claude_plugin_json_manifest_is_recognized(tmp_path):
    plugin_dir = tmp_path / "json-plugin"
    (plugin_dir / ".claude-plugin").mkdir(parents=True)
    (plugin_dir / ".claude-plugin" / "plugin.json").write_text(
        json.dumps(
            {
                "name": "json-plugin",
                "description": "Loaded from a Claude Code style manifest",
                "version": "1.0.0",
                "author": {"name": "Someone"},
            }
        )
    )
    write_skill(plugin_dir / "skills", "greet", "greet", "Greets the user.")

    mp = _load(directory=tmp_path)

    cap = mp.resolve("json-plugin.greet")
    assert cap.type == CapabilityType.SKILL
    plugin = _plugin(mp, "json-plugin")
    assert (plugin.description, plugin.version) == (
        "Loaded from a Claude Code style manifest",
        "1.0.0",
    )


def test_claude_plugin_json_keywords_fall_back_to_tags(tmp_path):
    plugin_dir = tmp_path / "json-plugin"
    (plugin_dir / ".claude-plugin").mkdir(parents=True)
    (plugin_dir / ".claude-plugin" / "plugin.json").write_text(
        json.dumps({"name": "json-plugin", "description": "d", "keywords": ["alpha", "beta"]})
    )
    write_skill(plugin_dir / "skills", "greet", "greet")

    assert _plugin(_load(directory=tmp_path), "json-plugin").tags == ["alpha", "beta"]


def test_native_plugin_yaml_takes_priority_over_plugin_json(tmp_path):
    plugin_dir = tmp_path / "both"
    plugin_dir.mkdir()
    (plugin_dir / "plugin.yaml").write_text("name: From YAML\ndescription: native manifest wins\n")
    (plugin_dir / ".claude-plugin").mkdir()
    (plugin_dir / ".claude-plugin" / "plugin.json").write_text(
        '{"name": "From JSON", "description": "ignored"}'
    )
    write_skill(plugin_dir / "skills", "greet", "greet")

    plugin = _plugin(_load(directory=tmp_path), "both")

    assert (plugin.name, plugin.description) == ("From YAML", "native manifest wins")


def test_directory_without_a_manifest_is_skipped(tmp_path):
    write_skill(tmp_path / "no-manifest" / "skills", "greet", "greet")

    assert _load(directory=tmp_path).list_enabled() == []


def test_plugin_id_falls_back_to_the_directory_name_not_the_manifest_name(tmp_path):
    plugin_dir = tmp_path / "dir-name"
    plugin_dir.mkdir()
    (plugin_dir / "plugin.yaml").write_text("name: Pretty Name\n")
    write_skill(plugin_dir / "skills", "greet", "greet")

    assert [p.plugin_id for p in _load(directory=tmp_path).list_enabled()] == ["dir-name"]


def test_manifest_can_declare_plugin_id(tmp_path):
    plugin_dir = tmp_path / "dir-name"
    plugin_dir.mkdir()
    (plugin_dir / "plugin.yaml").write_text("pluginId: declared\n")
    write_skill(plugin_dir / "skills", "greet", "greet")

    assert [p.plugin_id for p in _load(directory=tmp_path).list_enabled()] == ["declared"]


def test_plugin_without_loadable_capabilities_is_skipped(tmp_path):
    plugin_dir = tmp_path / "empty"
    plugin_dir.mkdir()
    (plugin_dir / "plugin.yaml").write_text("name: Empty\n")

    assert _load(directory=tmp_path).list_enabled() == []


def test_missing_plugin_directory_is_tolerated(tmp_path):
    assert _load(directory=tmp_path / "does-not-exist").list_enabled() == []


def test_duplicate_plugin_id_across_directories_keeps_the_first(tmp_path):
    project, user = tmp_path / "project", tmp_path / "user"
    for base, label in ((project, "from project dir"), (user, "from user dir")):
        plugin_dir = base / "demo"
        plugin_dir.mkdir(parents=True)
        (plugin_dir / "plugin.yaml").write_text(f"name: Demo\ndescription: {label}\n")
        write_skill(plugin_dir / "skills", "hello", "hello", label)

    mp = _load(directory=[project, user])

    (plugin,) = [p for p in mp.list_enabled() if p.plugin_id == "demo"]
    assert plugin.description == "from project dir"


def test_cache_style_directory_registers_under_the_parent_dir_name_not_the_hash(tmp_path):
    hash_dir = tmp_path / "cache" / "claude-md-management" / "abc123def456"
    (hash_dir / ".claude-plugin").mkdir(parents=True)
    # real Claude Code manifests usually declare "name" but not "pluginId"
    (hash_dir / ".claude-plugin" / "plugin.json").write_text(
        '{"name": "claude-md-management", "version": "1.0.0"}'
    )
    write_skill(hash_dir / "skills", "do-something", "do-something")

    mp = _load(plugin_directory=hash_dir)

    assert [p.plugin_id for p in mp.list_enabled()] == ["claude-md-management"]
    mp.disable("claude-md-management")  # must act on the real id
    assert mp.list_enabled() == []


def test_plugin_directory_without_manifest_is_skipped(tmp_path):
    write_skill(tmp_path / "skills", "greet", "greet")

    assert _load(plugin_directory=tmp_path).list_enabled() == []


# ---------------------------------------------------------------- flat skills


def test_skills_directory_loads_each_skill_as_its_own_plugin_with_the_bare_name_as_id(tmp_path):
    write_skill(
        tmp_path,
        "tang-poetry-composer",
        "tang-poetry-composer",
        "Compose classical Tang poetry.",
        "Body text.",
    )

    mp = _load(skills_directory=tmp_path)

    # the bare directory name, NOT "tang-poetry-composer.tang-poetry-composer"
    cap = mp.resolve("tang-poetry-composer")
    assert cap.type == CapabilityType.SKILL
    assert cap.skill.name == "tang-poetry-composer"
    assert cap.plugin_id == "tang-poetry-composer"


def test_directory_loading_does_not_fall_back_to_bare_skills(tmp_path):
    write_skill(tmp_path, "tang-poetry-composer", "tang-poetry-composer")

    assert _load(directory=tmp_path).list_enabled() == []


def test_skills_directory_skips_directories_without_skill_md(tmp_path):
    (tmp_path / "not-a-skill").mkdir()
    write_skill(tmp_path, "real", "real")

    assert [p.plugin_id for p in _load(skills_directory=tmp_path).list_enabled()] == ["real"]


def test_missing_skills_directory_is_tolerated_with_a_warning(tmp_path, caplog):
    with caplog.at_level("WARNING", logger="regnexe.marketplace"):
        assert _load(skills_directory=tmp_path / "nope").list_enabled() == []

    assert "Skills directory not found" in caplog.text


def test_directories_expand_the_home_shortcut(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    write_skill(tmp_path / ".rex" / "skills", "home-skill", "home-skill")

    assert [p.plugin_id for p in _load(skills_directory="~/.rex/skills").list_enabled()] == [
        "home-skill"
    ]


# ---------------------------------------------------------------- SKILL.md parsing


def test_skill_md_fields(tmp_path):
    skill_dir = write_skill(
        tmp_path,
        "review",
        "review",
        "Reviews code.",
        "Step 1.\nStep 2.",
        extra_frontmatter="allowed-tools: Read, Grep\nlicense: MIT\nmetadata:\n  team: core\n",
    )

    spec = load_skill_spec(skill_dir)

    assert spec.name == "review" and spec.description == "Reviews code."
    assert spec.instructions == "Step 1.\nStep 2."
    assert spec.allowed_tools == ["Read", "Grep"]
    assert spec.license == "MIT" and spec.metadata == {"team": "core"}
    assert spec.path == str(skill_dir.resolve())


def test_skill_md_allowed_tools_accepts_a_yaml_list(tmp_path):
    skill_dir = write_skill(tmp_path, "s", "s", extra_frontmatter="allowed-tools: [a, b]\n")

    assert load_skill_spec(skill_dir).allowed_tools == ["a", "b"]


def test_skill_name_falls_back_to_the_directory_name(tmp_path):
    (tmp_path / "unfenced").mkdir()
    (tmp_path / "unfenced" / "SKILL.md").write_text(
        "name: x\ndescription: no fences here\n\nJust text.\n"
    )

    spec = load_skill_spec(tmp_path / "unfenced")

    assert spec.name == "unfenced"
    assert "Just text." in spec.instructions


def test_missing_skill_md_raises(tmp_path):
    (tmp_path / "empty").mkdir()

    try:
        load_skill_spec(tmp_path / "empty")
    except FileNotFoundError as exc:
        assert "SKILL.md" in str(exc)
    else:
        raise AssertionError("expected FileNotFoundError")


# ---------------------------------------------------------------- tools/ scripts


def test_script_tools_are_loaded_and_run(tmp_path):
    plugin_dir = tmp_path / "scripts-plugin"
    (plugin_dir / "tools").mkdir(parents=True)
    (plugin_dir / "plugin.yaml").write_text("name: Scripts\n")
    (plugin_dir / "tools" / "echo_args.py").write_text(
        "import sys\n\nif __name__ == '__main__':\n    print('args=' + '|'.join(sys.argv[1:]))\n"
    )
    (plugin_dir / "tools" / "echo_args.yaml").write_text(
        "description: Echo the arguments\ntags: [demo]\n"
    )
    (plugin_dir / "tools" / "shout.sh").write_text('echo "hello $1"\n')

    mp = _load(directory=tmp_path)

    echo = mp.resolve("scripts-plugin.echo_args")
    assert echo.type == CapabilityType.MCP_TOOL
    assert (echo.description, echo.tags) == ("Echo the arguments", ["demo"])
    assert isinstance(echo.tool, BaseTool)
    assert echo.tool.invoke({"arguments": "a 'b c'"}) == "args=a|b c"
    assert mp.resolve("scripts-plugin.shout").tool.invoke({"arguments": "world"}) == "hello world"


def test_library_only_python_and_unsupported_scripts_are_not_tools(tmp_path):
    plugin_dir = tmp_path / "p"
    (plugin_dir / "tools").mkdir(parents=True)
    (plugin_dir / "plugin.yaml").write_text("name: P\n")
    (plugin_dir / "tools" / "utils.py").write_text("def helper():\n    return 1\n")
    (plugin_dir / "tools" / "notes.txt").write_text("not a script")
    (plugin_dir / "tools" / "real.py").write_text("if __name__ == '__main__':\n    print('ok')\n")

    mp = _load(directory=tmp_path)

    assert [c.capability_id for c in mp.search("")] == ["p.real"]


def test_script_tool_reports_failures_and_runs_in_the_plugin_dir(tmp_path):
    plugin_dir = tmp_path / "p"
    (plugin_dir / "tools").mkdir(parents=True)
    (plugin_dir / "plugin.yaml").write_text("name: P\n")
    (plugin_dir / "tools" / "fail.py").write_text(
        "import sys, os\nif __name__ == '__main__':\n    print(os.getcwd())\n    sys.stderr.write('boom')\n    sys.exit(3)\n"
    )

    out = _load(directory=tmp_path).resolve("p.fail").tool.invoke({"arguments": ""})

    assert str(plugin_dir.resolve()) in out
    assert "[exit code 3]" in out and "boom" in out


# ---------------------------------------------------------------- subagents/


def test_subagent_directories_load_from_agent_md(tmp_path):
    plugin_dir = tmp_path / "team"
    agent_dir = plugin_dir / "subagents" / "data-analyst"
    agent_dir.mkdir(parents=True)
    (plugin_dir / "plugin.yaml").write_text("name: Team\n")
    (agent_dir / "AGENT.md").write_text(
        "---\nname: data-analyst\ndescription: Analyses data\nmodel: aliyun:qwen-plus\n"
        "tools: [get_weather, fetch]\n---\nYou analyse data.\n"
    )

    cap = _load(directory=tmp_path).resolve("team.data-analyst")

    assert cap.type == CapabilityType.SUB_AGENT
    assert cap.sub_agent == {
        "name": "data-analyst",
        "description": "Analyses data",
        "system_prompt": "You analyse data.",
        "tools": ["get_weather", "fetch"],
        "model": "aliyun:qwen-plus",
    }


def test_a_broken_capability_does_not_take_down_its_plugin(tmp_path):
    plugin_dir = tmp_path / "p"
    (plugin_dir / "subagents" / "no-agent-md").mkdir(parents=True)
    (plugin_dir / "plugin.yaml").write_text("name: P\n")
    write_skill(plugin_dir / "skills", "fine", "fine")

    mp = _load(directory=tmp_path)

    assert [c.capability_id for c in mp.search("")] == ["p.fine"]


def test_same_name_tool_and_skill_in_one_plugin_conflict_and_skip_the_plugin(tmp_path, caplog):
    plugin_dir = tmp_path / "p"
    (plugin_dir / "tools").mkdir(parents=True)
    (plugin_dir / "plugin.yaml").write_text("name: P\n")
    (plugin_dir / "tools" / "foo.py").write_text("if __name__ == '__main__':\n    print(1)\n")
    write_skill(plugin_dir / "skills", "foo", "foo")

    with caplog.at_level("WARNING", logger="regnexe.marketplace"):
        mp = _load(directory=tmp_path)

    assert mp.list_enabled() == []
    assert "p.foo" in caplog.text


def test_manifest_loader_uses_the_plugin_dir_as_fallback_id(tmp_path):
    plugin_dir = tmp_path / "some-dir"
    plugin_dir.mkdir()
    (plugin_dir / "plugin.yaml").write_text("name: X\n")
    write_skill(plugin_dir / "skills", "s", "s")
    loader = ManifestPluginLoader()

    descriptor = loader.load(plugin_dir, loader.load_manifest(plugin_dir))

    assert descriptor.plugin_id == "some-dir"
